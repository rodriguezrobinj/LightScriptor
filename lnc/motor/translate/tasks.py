"""Lo que se pide a un motor: traducir un lote, revisarlo, proponer glosario y personajes, ayudar en el editor y su
lista de modelos."""
import json
import re

from lnc.util import registro

from . import transport
from .chat import _chat, _json, _Mismatch, _parse
from .checks import faults
from .engines import AI, CHAPTER, CONTEXT, ENGINES, GATEWAY_TIP, LANG_NAMES
from .machine import machine
from .prompts import CHAPTER_INTRO, _message, instructions, series_names
from .segments import _fix
from .transport import TranslateError, _request


@registro.timed
def translate(name, texts, src, dst, api_key="", model="", base="", glossary=(), context=(), style=None):
    """Traduce texts (un lote de batches) con el motor name; devuelve una traducción por texto, en orden.
    context: [(original, traducción)] de los párrafos anteriores. style: lo de instructions más "chapter", el
    capítulo original entero (solo la IA lo usa), y "kept", los nombres que se quedan como en el original (los demás
    motores: la IA ya los deja). TranslateError si no se puede."""
    engine = ENGINES[name]
    if engine["kind"] not in AI:
        out = machine(engine["kind"], texts, src, dst, api_key, context, glossary, (style or {}).get("kept") or ())
    else:
        model, base = model or engine.get("model", ""), base or engine["base"]
        system, chapter = instructions(src, dst, glossary, style), str((style or {}).get("chapter") or "")
        # Un capítulo que cabe en el lote ya va entero en él
        cached = CHAPTER_INTRO + chapter if sum(map(len, texts)) + 200 < len(chapter) <= CHAPTER else ""

        def ask(part, before, hints=None):
            return _parse(_chat(name, engine, system, _message(part, before, hints), api_key, model, base, cached),
                          len(part))

        def run(part, before):
            try:
                return ask(part, before)
            except _Mismatch:
                if len(part) == 1:
                    raise TranslateError(f"{name} no devolvió la traducción de un párrafo. Prueba otro modelo.") \
                        from None
                half = len(part) // 2  # juntó o saltó párrafos: con menos de golpe suele cuadrar
                first = run(part[:half], before)
                return first + run(part[half:], (list(before) + list(zip(part[:half], first)))[-CONTEXT:])

        def wrong(part, new):
            return faults(list(zip(part, map(_fix, part, new))), dst, glossary)

        out = run(list(texts), list(context)[-CONTEXT:])
        flagged = {n: found for n, found in enumerate(wrong(texts, out)) if found}
        if flagged:  # segunda pasada: solo los dudosos, con su motivo; una petición más por lote como mucho
            order = sorted(flagged)
            part = [texts[n] for n in order]
            try:
                again = ask(part, list(context)[-CONTEXT:], {i + 1: flagged[n] for i, n in enumerate(order)})
            except (_Mismatch, TranslateError):
                again = []  # la primera traducción vale
            for n, new, left in zip(order, again, wrong(part, again)):
                if len(left) < len(flagged[n]):
                    out[n] = new
    return [_fix(source, t) for source, t in zip(texts, out)]


REVIEW_CHAPTER = "The whole chapter in the original language, only as context (who speaks, each character's gender):\n"


def review(name, pairs, src, dst, api_key="", model="", base="", glossary=(), style=None):
    """La IA hace de editora: compara cada traducción con su original y dice solo lo que está mal. pairs: [(original,
    traducción)] (un lote). Devuelve, por par: None si está bien, {"problem" (en español), "fix" (el párrafo
    corregido)} si no, y False si no se pudo revisar (la respuesta no se entendía). style: "notes", "names" y "chapter",
    como en translate. Ve lo que las reglas de doubts no: sentido cambiado, frases omitidas, quién habla."""
    engine = ENGINES[name]
    if engine["kind"] not in AI:
        raise TranslateError("Solo una IA puede revisar la traducción: elige una en «Motor».")
    style, target = style or {}, LANG_NAMES.get(dst, dst)
    rules = [
        f"You are the editor of a light novel translated from {LANG_NAMES.get(src, src)} into {target}. Each numbered "
        f"paragraph comes with its source and its translation. Compare them and report only real errors:",
        "- the meaning changed, or a sentence or a detail was left out or added;",
        "- wrong speaker, gender or number, or a form of address (formal or informal) that does not fit the "
        "characters;",
        "- a glossary term that was not used;",
        f"- a literal calque or a phrase that does not sound natural in {target};",
        f"- a rare, bookish or archaic word where a young reader of light novels would expect an everyday one "
        f"(«anales», «alterno»): this is an error, not a style preference.",
        "Do not report style preferences, and do not rewrite a correct translation just to word it differently.",
        "Reply only with a JSON object with the paragraphs that have errors: map each one's number to an object with "
        f"\"problem\" (one short sentence in Spanish saying what is wrong) and \"fix\" (the whole corrected paragraph "
        f"in {target}, keeping its <i> and <b> tags and its \"[Nota: ...]\" marks). If every paragraph is fine, reply "
        "{}.",
    ]
    terms = [(a, b) for a, b in glossary if a and b]
    if terms:
        rules.append("Glossary (these translations are mandatory):\n" + "\n".join(f"{a} = {b}" for a, b in terms))
    rules += series_names(style)
    if str(style.get("notes") or "").strip():
        rules.append("Characters and style notes from the editor:\n" + style["notes"].strip())
    system, chapter = "\n".join(rules), str(style.get("chapter") or "")
    model, base = model or engine.get("model", ""), base or engine["base"]
    cached = REVIEW_CHAPTER + chapter if sum(len(a) for a, _ in pairs) + 200 < len(chapter) <= CHAPTER else ""

    def ask(part):
        user = "Paragraphs:\n" + json.dumps({str(n + 1): {"source": a, "translation": b}
                                             for n, (a, b) in enumerate(part)}, ensure_ascii=False, indent=0)
        data, out = _json(_chat(name, engine, system, user, api_key, model, base, cached)), [None] * len(part)
        for n, (source, text) in enumerate(part):
            found = data.get(str(n + 1))
            # Sin corrección no hay nada que ofrecer, y una igual a lo que hay no es un fallo
            if isinstance(found, dict) and isinstance(found.get("fix"), str) and found["fix"].strip():
                fix = " ".join(_fix(source, found["fix"]).split())
                if fix != " ".join(text.split()):
                    out[n] = {"problem": " ".join(str(found.get("problem") or "").split())
                              or "La IA propone otra traducción.", "fix": fix}
        return out

    def run(part):
        try:
            return ask(part)
        except _Mismatch:
            if len(part) == 1:
                return [False]
            half = len(part) // 2  # con menos de golpe suele responder bien
            return run(part[:half]) + run(part[half:])

    return run(list(pairs))


def propose(name, sample, src, dst, api_key="", model="", base="", names=(), text="", known=()):
    """Glosario y ficha de personajes que la IA saca de una muestra del libro, para que el usuario los revise:
    ([[original, traducción]], ["Nombre: género, cómo habla…"]). names: nombres propios frecuentes del tomo. text: el
    libro entero, para quitar las palabras comunes que la IA propone con mayúscula («Dress», «Twelve»). known: las
    notas que ya hay («Nombre: nota», de tomos anteriores); la IA devuelve la de uno de ellos, entera y ampliada, solo
    si la muestra cuenta algo que le falta."""
    engine = ENGINES[name]
    if engine["kind"] not in AI:
        raise TranslateError("El glosario y los personajes solo los puede proponer una IA: elige una en «Motor».")
    target = LANG_NAMES.get(dst, dst)
    system = (f"You prepare the translation of a light novel from {LANG_NAMES.get(src, src)} into {target}. Read the "
              f"sample and reply only with a JSON object with two keys:\n"
              f"\"glossary\": an object that maps each recurring term of this story in the original (character "
              f"names, places, organizations, skills, spells, items, ranks, titles, invented words; 60 at most) to "
              f"the translation to use always in {target}. Names keep their usual romanization. Forms of address and "
              f"titles (Lady, Lord, Sir, Miss, Mistress, Master) become what a reader of fantasy novels in {target} "
              f"expects, never a word-for-word calque"
              + (" (in Spanish: Lady Teto → Señorita Teto, a maid's Mistress → Ama, Sir → Señor; never «Dama»)"
                 if dst == "es" else "") + f". Never include common "
              f"words that only appear capitalized in a heading or a game status screen (Chapter, Dress, Twelve, "
              f"Killer), nor the names of the author, illustrator or translators.\n"
              f"\"characters\": an object that maps each character's name to a short note written in Spanish: "
              f"gender, approximate age or role, how they speak (formal, rough, childish...) and how they address "
              f"the others (de tú, de usted). Only what the sample shows; do not invent. Only what helps to translate "
              f"them: never plot events, fights, skills or numbers.")
    if known:
        system += ("\nSome characters already have a note from earlier volumes (given below). Include one of them in "
                   "\"characters\" only if the sample shows something important its note lacks (a new role, "
                   "relationship, way of speaking or of addressing someone); then write the whole note again, keeping "
                   "everything it already says and adding the new part.")
    user = (("Frequent names in the book: " + ", ".join(names) + "\n\n" if names else "")
            + ("Character notes already written:\n" + "\n".join(known) + "\n\n" if known else "") + "Sample:\n" + sample)
    try:
        data = _json(_chat(name, engine, system, user, api_key, model or engine.get("model", ""),
                           base or engine["base"]))
    except _Mismatch:
        raise TranslateError(f"{name} no devolvió una propuesta que se entienda. Prueba otro modelo.") from None
    both = [data.get(k) if isinstance(data.get(k), dict) else {} for k in ("glossary", "characters")]
    clean = [[(" ".join(str(a).split()), " ".join(str(b).split())) for a, b in d.items() if str(a).strip()
              and isinstance(b, str) and b.strip()] for d in both]
    lower = set(re.findall(r"(?<![^\W\d_])[a-zà-ÿ]+(?![^\W\d_])", text))
    # Una palabra sola que el libro también usa en minúscula es común: la IA ya la traduce bien según la frase
    terms = [[a, b] for a, b in clean[0] if " " in a or a.lower() not in lower or a.lower() == a]
    return terms, [f"{a}: {b}" for a, b in clean[1]]


def assist(name, action, text, src="auto", dst="es", api_key="", model="", base="", before=(), after=(), source="",
           glossary=(), notes="", instruction=""):
    """Propuesta de la IA para un párrafo o selección del editor: "retranslate" (desde source), "polish" (español
    natural sin cambiar sentido ni nombres), "dialogue" (puntuación de diálogo con raya — según la RAE) o "custom"
    (la instrucción del usuario; source, si hay, solo de referencia). Devuelve solo el texto propuesto."""
    engine = ENGINES.get(name)
    if not engine or "model" not in engine:
        raise TranslateError("Elige un motor de IA (OpenAI, Claude, Gemini…) en Traducir.")
    target, source = LANG_NAMES.get(dst, dst), (source or "").strip()
    if action == "retranslate":
        if not source:
            raise TranslateError("No hay texto original guardado para retraducir este párrafo.")
        rules = [
            f"You are a professional literary translator of light novels. Retranslate the original text from "
            f"{LANG_NAMES.get(src, src)} into natural, fluent {target}.",
            "- Translate meaning, tone and intent accurately, using everyday words a young reader of light novels expects.",
            "- Keep character names and glossary terms exact.",
            "- If the current translation is only a fragment of the original, return only the retranslation of that fragment.",
        ]
        if dst == "es":
            rules.append("- In Spanish, use em dashes (—) for dialogue and opening ¿ and ¡ marks according to RAE rules.")
    elif action == "polish":
        rules = [
            f"You are a literary editor of light novels writing in {target}. Polish the given text so it reads "
            f"naturally and fluently in {target}.",
            "- Do not change the meaning, tone, speaker, plot details or character names.",
            "- Avoid stiff, literal or bookish phrasing; keep everyday light novel prose.",
        ]
    elif action == "dialogue":
        rules = [
            "You are a Spanish copyeditor following RAE rules for narrative dialogue punctuation.",
            "- Fix only dialogue punctuation: open dialogue lines with an em dash (—) attached to the first word, "
            "set off narrator incisos with em dashes (—dijo él—), use opening ¿ and ¡, and replace dialogue quotation "
            "marks («», \"\", “”) with em dashes where appropriate.",
            "- Do NOT change, add or remove any words, names or meaning; adjust punctuation and capitalization after "
            "dashes only as required by RAE rules.",
        ]
    elif action == "custom":
        instruction = (instruction or "").strip()
        if not instruction:
            raise TranslateError("Escribe qué debe hacer la IA con el texto.")
        rules = [
            f"You are a literary editor of light novels writing in {target}. Rewrite the given text following "
            f"the user's instruction.",
            "- Change only what the instruction asks for; keep everything else (meaning, plot details, names) as is.",
            f"- The result must stay natural {target} light novel prose.",
            "User instruction (follow it exactly):\n" + instruction,
        ]
    else:
        raise TranslateError(f"Acción de asistente no reconocida: {action}.")
    rules += [
        "- Keep any inline markers or tags unchanged if present. Do not explain or add notes.",
        '- Reply only with a JSON object with a single key "text" containing the proposed text.',
    ]
    pairs, names = [], []
    for item in glossary or ():
        if isinstance(item, str):
            if item.strip():
                names.append(item.strip())
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            a, b = str(item[0]).strip(), str(item[1]).strip()
            if a and b:
                pairs.append((a, b))
            elif a or b:
                names.append(a or b)
    if pairs:
        rules.append("Glossary (always use these translations):\n" + "\n".join(f"{a} = {b}" for a, b in pairs))
    if names:
        rules.append("Names to keep unchanged:\n" + ", ".join(dict.fromkeys(names)))
    if (notes or "").strip():
        rules.append("Characters and style notes (always follow them):\n" + notes.strip())
    system = "\n".join(rules)
    parts = []
    prev = [str(p).strip() for p in (before or ()) if str(p).strip()][-2:]
    nxt = [str(p).strip() for p in (after or ()) if str(p).strip()][:2]
    if prev:
        parts.append("Previous paragraphs (context only, do not include them in the reply):\n" + "\n".join(prev))
    if action == "retranslate":
        parts.append("Original text to retranslate:\n" + source)
        if (text or "").strip():
            parts.append("Current translation (for reference):\n" + text)
    else:
        if action == "custom" and source:
            parts.append("Original text (reference only, do not translate it again):\n" + source)
        parts.append("Text to edit:\n" + text)
    if nxt:
        parts.append("Following paragraphs (context only, do not include them in the reply):\n" + "\n".join(nxt))
    user = "\n\n".join(parts)
    reply = _chat(name, engine, system, user, api_key, model or engine.get("model", ""), base or engine.get("base", ""))
    try:
        data = _json(reply)
        proposed = data.get("text")
        if not (isinstance(proposed, str) and proposed.strip()):
            only = [v for v in data.values() if isinstance(v, str) and v.strip()]
            if len(data) == 1 and only:
                proposed = only[0]
            else:
                raise _Mismatch()
    except _Mismatch:
        raise TranslateError(f"{name} no devolvió una propuesta que se entienda. Prueba otro modelo.") from None
    out = _fix(source or text, proposed)
    if "\n" not in text:
        out = " ".join(line.strip() for line in out.splitlines() if line.strip())
    return out


def models(name, api_key="", base=""):
    """Modelos que la API del motor ofrece hoy con esa clave, ordenados: los de ENGINES envejecen."""
    engine = ENGINES[name]
    base = (base or engine.get("base", "")).rstrip("/")
    if engine["kind"] == "anthropic":
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    else:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    data = _request(name, lambda: transport._get(f"{base}/models", headers), GATEWAY_TIP if engine.get("gateway") else "")
    try:
        return sorted({str(m["id"]).removeprefix("models/") for m in data["data"] if m.get("id")})
    except (TypeError, KeyError, AttributeError):
        raise TranslateError(f"{name} devolvió una lista de modelos que no se entiende.") from None
