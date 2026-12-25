"""Lo que se le pide a la IA al traducir: las reglas, el glosario, las notas y el mensaje con los párrafos."""
import json

from .engines import LANG_NAMES


def series_names(style):
    """La regla con los nombres que ya usan otros tomos, o nada. Solo orienta: el original manda."""
    names = style.get("names")
    return ["How other volumes of this series, already in the target language, write some names and terms. When the original "
            "means one of them, write it exactly like this. A name that only looks like one of them is someone else: leave "
            "it as it is.\n" + ", ".join(names)] if names else []


def instructions(src, dst, glossary=(), style=None):
    """Lo que se le pide a la IA: traducción literaria, diálogos naturales y las marcas intactas. style: lo elegido
    en «Glosario y estilo» (variant, honorifics, notes, examples [(original, traducción aprobada)]) y names, los nombres
    de la serie (canon.SeriesTerms)."""
    style = style or {}
    target = LANG_NAMES.get(dst, dst)
    rules = [
        f"You are a professional literary translator of light novels. Translate each paragraph from "
        f"{LANG_NAMES.get(src, src)} into {target}.",
        f"- Translate meaning, tone and intent, not word by word: it must read like a novel written in {target}.",
        # Making Magic con DeepSeek: «los larguísimos anales de este mundo alterno» no lo entiende quien lee novelas ligeras
        f"- Use the everyday words a young reader of light novels in {target} knows. Avoid rare, bookish or archaic "
        f"words: annals, alternate, verdant become history, other, green"
        + (" («la larga, larguísima historia de este otro mundo», not «los larguísimos anales de este mundo alterno»)"
           if dst == "es" else "")
        + ". Keep a formal word only where the original is deliberately formal (a goddess, a king, an old text).",
        "- Dialogue must sound natural and spoken, fitting each character's personality, age and relationships. "
        "Use the colloquial expressions a native speaker would use; avoid stiff or calqued phrasing.",
        "- Work out who is speaking and each character's gender from the context and the character notes. Keep "
        f"gender agreement and the way each pair of characters address each other (formal or informal) consistent "
        f"in {target}.",
        "- Adapt interjections, onomatopoeia, idioms and set phrases to what a native reader expects; never leave "
        "them half translated.",
        f"- Use the punctuation and typographic conventions of {target}.",
    ]
    if dst == "es":
        rules.append("- In Spanish, dialogue lines use the em dash (—) instead of quotation marks, even when the "
                     "source marks them with «», \"\" or “”, with dialogue tags also set off by em dashes, and opening "
                     "¿ and ¡ marks. After ! or ? the narration that follows opens with its own dash: «—¡Ven! —Y "
                     "se fue.».")
        if style.get("variant") == "es-ES":
            rules.append("- Write in European Spanish (Spain): «vosotros» for the informal plural and the vocabulary "
                         "used in Spain.")
        elif style.get("variant") == "es-419":
            rules.append("- Write in neutral Latin American Spanish: «ustedes», never «vosotros», and vocabulary "
                         "understood across Latin America; avoid words used only in Spain or in a single country.")
    rules.append("- Keep <i> and <b> tags around the equivalent words. Keep every \"[Nota: ...]\" mark with the word "
                 "\"Nota\" unchanged, translating only the text inside. Keep every ⟦1⟧, ⟦2⟧... mark (a small "
                 "picture inside the sentence) unchanged, next to the words it goes with.")
    if style.get("honorifics", True):
        rules.append("- Keep Japanese honorifics (-san, -sama, -kun, -chan, senpai...) and character names as they "
                     "are, unless the glossary says otherwise.")
    else:
        rules.append(f"- Do not keep Japanese honorifics (-san, -sama, -kun, -chan, senpai...): drop them or show the "
                     f"relationship the way {target} does (forms of address, titles, tone). Keep character names as "
                     f"they are, unless the glossary says otherwise.")
    rules += ["- Do not merge, split, skip, summarize or explain paragraphs. Do not add notes or comments.",
              "- Reply only with a JSON object that maps each paragraph number to its translation, with the same "
              "numbers as the input."]
    pairs = [(a, b) for a, b in glossary if a and b]
    if pairs:
        rules.append("Glossary (always use these translations):\n" + "\n".join(f"{a} = {b}" for a, b in pairs))
    rules += series_names(style)
    if str(style.get("notes") or "").strip():
        rules.append("Characters and style notes from the editor (always follow them):\n" + style["notes"].strip())
    if style.get("examples"):
        rules.append("Translations the editor approved, as a reference for the style wanted:\n"
                     + "\n".join(f"{a}\n→ {b}" for a, b in style["examples"]))
    return "\n".join(rules)


def _message(texts, context, hints=None):
    """hints: {número de párrafo: [fallos de la traducción anterior]}, en la segunda pasada."""
    parts = []
    if context:
        parts.append("Previous paragraphs, for context only (do not translate them):\n"
                     + "\n".join(f"{a}\n→ {b}" for a, b in context))
    if hints:
        parts.append("Your previous translation of these paragraphs had problems (described in Spanish). Translate "
                     "them again without them:\n" + "\n".join(f"{n}: {'; '.join(found)}" for n, found in hints.items()))
    parts.append("Paragraphs:\n" + json.dumps({str(n + 1): t for n, t in enumerate(texts)}, ensure_ascii=False,
                                               indent=0))
    return "\n\n".join(parts)


CHAPTER_INTRO = ("The whole chapter in the original language, only as context (who speaks, each character's gender, "
                 "the tone, what comes next). Translate only the paragraphs you are asked for:\n")
