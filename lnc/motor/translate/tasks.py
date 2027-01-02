"""Lo que se pide a un motor: traducir un lote, revisarlo, resumir un capítulo, proponer glosario y personajes, ayudar en el
editor y su lista de modelos."""
import math
import re

from lnc.util import registro

from . import cli, opencode, transport
from .chat import Reply, _chat, _json, _Mismatch, _text, finish_of, found_in
from .checks import damage, faults
from .engines import AI, CONTEXT, ENGINES, GATEWAY_TIP, LANG_NAMES
from .extras import gate
from .machine import machine
from .prompts import DATA_ONLY, review_messages, translate_messages
from .segments import _fix, batches, cut_up, pieces, whole
from .transport import TranslateCancelled, TranslateError, _request, failure


class _Asker:
    """Las peticiones de un lote a una IA. Cada una se pide una vez; lo que falte, otra vez solo, y lo que no se entienda, en
    dos mitades. most: peticiones como mucho, para que un modelo que no obedece no gaste sin fin."""

    def __init__(self, name, api_key, model, base, src, dst, glossary, style, count):
        self.name, self.engine, self.key = name, ENGINES[name], api_key
        self.model, self.base = model or self.engine.get("model", ""), base or self.engine["base"]
        self.src, self.dst, self.glossary, self.style = src, dst, glossary, style or {}
        self.left = 4 + 2 * math.ceil(math.log2(count + 1))
        self.problems = {}  # posición -> por qué no hay traducción

    def chat(self, messages):
        system, cached, user = messages
        self.left -= 1
        return _chat(self.name, self.engine, system, user, self.key, self.model, self.base, cached)

    def ask(self, part, before, hints=None):
        """(respuesta, {posición: traducción})."""
        reply = self.chat(translate_messages(part, self.src, self.dst, self.glossary, before, self.style, hints))
        return reply, found_in(reply, len(part))

    def run(self, part, before):
        """[traducción o None] de part, en orden."""
        out, waiting = [None] * len(part), [list(range(len(part)))]
        while waiting:
            group = waiting.pop(0)
            if self.left <= 0:
                self.problems |= dict.fromkeys(group, f"{self.name} no devolvió la traducción de un párrafo. Prueba otro modelo.")
                continue
            first = group[0]
            near = [*before, *((part[n], out[n]) for n in range(first) if out[n])][-max(CONTEXT, len(before)):]
            try:
                reply, found = self.ask([part[n] for n in group], near)
            except TranslateError as e:
                if e.kind == "politica":
                    content = _text(getattr(e, "content", ""))
                    for n, text in found_in(Reply(content, "refused"), len(group)).items():
                        out[group[n]] = text
                if e.kind != "tamaño" or len(group) == 1:
                    e.got = out
                    raise
                reply, found = "", {}
            for n, text in found.items():
                out[group[n]] = text
            missing = [n for n in group if out[n] is None]
            if finish_of(reply) == "refused":
                error = transport.policy_error(self.name)
                error.got = out
                raise error
            if not missing:
                continue
            if found:
                waiting.insert(0, missing)
            elif len(group) == 1:
                self.problems[first] = f"{self.name} no devolvió la traducción de un párrafo. Prueba otro modelo."
            else:  # juntó o saltó párrafos: con menos de golpe suele cuadrar
                half = len(group) // 2
                waiting[:0] = [group[:half], group[half:]]
        return out


def _polish(asker, texts, out, context, dst, glossary, note, first=None, letters=None):
    """Segunda pasada: solo los dudosos, con su motivo; una petición más por lote como mucho. Cada corrección se mira igual
    que la primera y solo se queda si es mejor. first: guarda lo ya traducido antes de esperar a otra petición."""
    here = [n for n, text in enumerate(out) if text is not None]

    def wrong(order, new):
        return faults([(texts[n], _fix(texts[n], t)) for n, t in zip(order, new)], dst, glossary)

    flagged = {n: found for n, found in zip(here, wrong(here, [out[n] for n in here])) if found}
    # Un párrafo que fue por trozos no cabe entero en otra petición: se queda como dudoso
    kind = asker.engine["kind"]
    order = [n for n in sorted(flagged) if len(pieces(texts[n], kind, letters)) == 1]
    if not order or asker.left <= 0:
        return
    order = [order[i] for i in batches([texts[n] for n in order], kind, letters)[0]]
    if first is not None:
        first([text and _fix(source, text) for source, text in zip(texts, out)])
    try:
        _, found = asker.ask([texts[n] for n in order], context, {i + 1: flagged[n] for i, n in enumerate(order)})
    except TranslateCancelled:
        return  # pausado: la primera traducción vale
    except TranslateError as e:
        if e.kind == "politica":
            e.got = out
            raise
        if note:
            note(f"No se pudo repasar lo dudoso de un lote: {e}")
        return
    kept = 0
    for i, n in enumerate(order):
        if i not in found:
            continue
        left = wrong([n], [found[i]])[0]
        if len(left) < len(flagged[n]) and len(damage(texts[n], _fix(texts[n], found[i]))) <= len(
                damage(texts[n], _fix(texts[n], out[n]))):
            out[n] = found[i]
            kept += 1
    if note and kept < len(order):
        note(f"La IA repasó {len(order)} párrafos dudosos y mejoró {kept}: los demás siguen como dudosos.")


def attempt(name, texts, src, dst, api_key="", model="", base="", glossary=(), context=(), style=None, letters=None,
            polish=True, first=None, note=None):
    """Como translate, pero lo que no se pudo traducir no tira lo demás: ([traducción o None], {posición: por qué}).
    letters: letras por petición como mucho. polish: la segunda pasada de lo dudoso. first: recibe las traducciones que ya hay
    si va a hacer falta esa pasada. note: recibe lo que la persona deba saber sin ser un error. Si algo lo corta a medias
    (una pausa, la red), el error lleva en got lo que ya estaba traducido."""
    kind, style = ENGINES[name]["kind"], style or {}
    parts, owner, gaps, groups, problems = cut_up(texts, kind, letters)
    most = style.get("near") or CONTEXT
    context, asker, got, stopped = list(context)[-most:], None, [], None
    try:
        for batch in groups:
            part = [parts[n] for n in batch]
            near = (context + [(a, b) for a, b in zip(parts, got) if b])[-most:]
            if kind not in AI:
                got += machine(kind, part, src, dst, api_key, near, glossary, style.get("kept") or ())
                continue
            asker = _Asker(name, api_key, model, base, src, dst, glossary, style, len(part))
            new = asker.run(part, near)
            problems |= {owner[batch[i]]: why for i, why in asker.problems.items()}
            got += new
    except TranslateError as e:
        stopped = e
        got += e.got or []
        got += [None] * (len(parts) - len(got))
    out = [None] * len(texts)
    for n in range(len(texts)):
        mine = [i for i, own in enumerate(owner) if own == n]
        if mine and all(got[i] for i in mine):
            out[n] = _fix(texts[n], whole([got[i] for i in mine], [gaps[i] for i in mine], dst))
    if stopped:
        if stopped.kind == "politica" and gate() is None and not all(out):
            return out, {n: str(stopped) for n, text in enumerate(out) if not text}
        stopped.got = out if any(out) else None
        raise stopped
    if polish and asker and any(out):
        _polish(asker, texts, out, context, dst, glossary, note, first, letters)
        out = [_fix(source, t) if t else t for source, t in zip(texts, out)]
    return out, problems


@registro.timed
def translate(name, texts, src, dst, api_key="", model="", base="", glossary=(), context=(), style=None):
    """Traduce texts (un lote de batches) con el motor name; devuelve una traducción por texto, en orden.
    context: [(original, traducción)] de los párrafos anteriores. style: lo de instructions más "chapter", el
    capítulo original entero (solo la IA lo usa), "summary" y "after" (context.py) y "kept", los nombres que se quedan como
    en el original (los demás motores: la IA ya los deja). TranslateError si no se puede."""
    out, problems = attempt(name, texts, src, dst, api_key, model, base, glossary, context, style)
    if problems:
        raise failure(next(iter(problems.values())), "contenido")
    return out


def _verdict(found, source, text):
    """Lo que dice la IA de un párrafo: None si está bien, False si no se entiende, o {"problem", "fix"}. Un problema sin
    corrección sigue siendo un problema; una corrección igual a lo que hay, no."""
    if found is None:
        return None
    if not isinstance(found, dict) or not all(isinstance(found.get(k) or "", str) for k in ("problem", "fix")):
        return False
    problem, fix = " ".join((found.get("problem") or "").split()), (found.get("fix") or "").strip()
    if fix:
        fix = " ".join(_fix(source, fix).split())
        if fix == " ".join(text.split()):
            return None
        if damage(source, fix) and not damage(source, text):  # arregla la frase y rompe la cursiva: el problema se dice
            fix = ""
        return {"problem": problem or "La IA propone otra traducción.", "fix": fix}
    return {"problem": problem, "fix": ""} if problem else False


def review(name, pairs, src, dst, api_key="", model="", base="", glossary=(), style=None):
    """La IA hace de editora: compara cada traducción con su original y dice solo lo que está mal. pairs: [(original,
    traducción)] (un lote). Devuelve, por par: None si está bien, {"problem" (en español), "fix" (el párrafo
    corregido, o "" si no lo dio)} si no, y False si no se pudo revisar (la respuesta no se entendía). style: "notes",
    "names" y "chapter", como en translate. Ve lo que las reglas de doubts no: sentido cambiado, frases omitidas, quién
    habla."""
    if ENGINES[name]["kind"] not in AI:
        raise TranslateError("Solo una IA puede revisar la traducción: elige una en «Motor».")
    asker = _Asker(name, api_key, model, base, src, dst, glossary, style, len(pairs))

    def ask(part):
        reply = asker.chat(review_messages(part, src, dst, glossary, style))
        why = finish_of(reply)
        if why == "refused":
            raise transport.policy_error(name)
        try:
            if why == "length":
                raise _Mismatch()
            data = _json(reply)
        except _Mismatch:
            return None
        if set(data) - {str(n + 1) for n in range(len(part))}:  # habla de un párrafo que no se le dio: no se sabe de cuál
            return [False] * len(part)
        return [_verdict(data.get(str(n + 1)), a, b) for n, (a, b) in enumerate(part)]

    def run(part):
        out = ask(part) if asker.left > 0 else [False] * len(part)
        if out is not None:
            return out
        if len(part) == 1:
            return [False]
        half = len(part) // 2  # con menos de golpe suele responder bien
        return run(part[:half]) + run(part[half:])

    try:
        return run(list(pairs))
    except TranslateError as error:
        if error.kind == "politica" and gate() is None:
            return [False] * len(pairs)
        raise


def summary_messages(text, src, previous="", partial=False):
    system = (f"You prepare the translation of a light novel written in {LANG_NAMES.get(src, src)}. Summarize this chapter in "
              f"English for the translator, in 200 words at most: who appears, each one's gender and who speaks to whom and how "
              f"(formal or informal), what happens in order, where, and the tone. Use prior context only to resolve references and relationships. "
              "Keep uncertainty, distinguish facts from guesses. Do not invent. "
              + DATA_ONLY + ' Reply only with a JSON object with a single key "summary".')
    if partial:
        system += " This is a continuation of the SAME chapter. Update the running summary, retaining earlier events and changes in relationships."
        return system, "", f"Running summary:\n{previous}\n\nNext part:\n{text}"
    return system, "", (f"Summary of the previous chapter:\n{previous}\n\n" if previous else "") + "Chapter:\n" + text


def summarize(name, text, src, api_key="", model="", base="", previous="", partial=False):
    """Resumen de un capítulo original para los perfiles que no lo mandan entero. TranslateError si no se puede."""
    engine = ENGINES[name]
    if engine["kind"] not in AI:
        raise TranslateError("Solo una IA puede resumir un capítulo.")
    system, _, user = summary_messages(text, src, previous, partial)
    try:
        found = _json(_chat(name, engine, system, user, api_key, model or engine.get("model", ""),
                            base or engine["base"])).get("summary")
    except _Mismatch:
        found = None
    if not isinstance(found, str) or not found.strip():
        raise failure(f"{name} no devolvió un resumen que se entienda.", "contenido")
    return " ".join(found.split())[:2000]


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


class ModelList(list):
    """Conserva la tarifa de texto publicada sin guardar la respuesta del servidor."""

    def __init__(self, rows):
        self.rates = {}
        names = set()
        for row in rows:
            if not row.get("id"):
                continue
            model = str(row["id"]).removeprefix("models/")
            names.add(model)
            rate = row.get("pricing")
            if not isinstance(rate, dict):
                continue
            try:
                amounts = [float(rate[k]) for k in ("prompt", "completion")] + [float(rate.get("request", 0))]
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            if all(math.isfinite(n) and n >= 0 for n in amounts):
                self.rates[model] = "De pago" if any(amounts) else "Gratis"
        super().__init__(sorted(names))


def models(name, api_key="", base=""):
    """Modelos que la API del motor ofrece hoy con esa clave, ordenados: los de ENGINES envejecen."""
    engine = ENGINES[name]
    base = (base or engine.get("base", "")).rstrip("/")
    if engine["kind"] == "cli":
        return cli.models(name, engine["cli"])
    if engine["kind"] == "opencode":
        return opencode.models(bool(engine.get("configured")))
    if engine["kind"] == "anthropic":
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    else:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    data = _request(name, lambda: transport._get(f"{base}/models", headers), GATEWAY_TIP if engine.get("gateway") else "",
                    secret=api_key)
    try:
        return ModelList(data["data"])
    except (TypeError, KeyError, AttributeError):
        raise TranslateError(f"{name} devolvió una lista de modelos que no se entiende.") from None
