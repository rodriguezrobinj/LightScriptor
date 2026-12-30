"""Reglas de gramática propias, de la persona o de la serie, y excepciones a las de LanguageTool. Se aplican a los fallos ya
guardados, así que cambiarlas vale al momento y no obliga a volver a revisar el libro."""
import re

WHERE = ("todo", "diálogos", "narración")
DIALOGUE = re.compile(r"\s*[—―–─«“\"‘「『-]")
MAX_RULES, MAX_TEXT = 300, 300
# shortcut: una repetición dentro de otra («(a+)+») puede tardar siglos y re no tiene límite de tiempo; se rechaza sin
# distinguir las inofensivas. Si alguien las necesita, revisar en un proceso con tiempo máximo.
NESTED = re.compile(r"\((?:[^()\\]|\\.)*[+*}](?:[^()\\]|\\.)*\)\s*[+*{]")
FORMAL = re.compile(r"(?<!\w)usted(?!\w)", re.I)
FAMILIAR = re.compile(r"(?<!\w)(?:tú|contigo|tuy[oa]s?|eres|tienes|quieres|puedes|sabes|haces|dices|vienes)(?!\w)", re.I)
SENTENCE = re.compile(r"[^.!?…]+[.!?…]+[»”\"')\]]*")


def pattern_of(rule):
    """La expresión de una regla. ValueError, en español, si no se puede usar."""
    find = rule["find"]
    if not find or len(find) > MAX_TEXT:
        raise ValueError("Escribe qué hay que buscar (300 letras como mucho).")
    if not rule.get("regex"):
        find = rf"(?<!\w){re.escape(find)}(?!\w)"
    elif NESTED.search(find):
        raise ValueError("La expresión repite algo que ya se repite, y podría no acabar nunca.")
    try:
        found = re.compile(find, 0 if rule.get("case") else re.I)
    except (re.error, OverflowError) as e:
        raise ValueError(f"La expresión no es válida: {e}.") from e
    if found.match(""):
        raise ValueError("La expresión encaja con un texto vacío.")
    return found


def clean(raw):
    """Las reglas guardadas que sirven. Una propia: {"find", "replace", "why", "where", "regex", "case"}; una excepción: {"rule":
    el nombre de la de LanguageTool, "where"}."""
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or len(out) >= MAX_RULES:
            continue
        where = item.get("where") if item.get("where") in WHERE else WHERE[0]
        if isinstance(item.get("rule"), str) and item["rule"]:
            out.append({"rule": item["rule"][:100], "where": where})
        elif isinstance(item.get("find"), str):
            rule = {"find": item["find"], "replace": str(item.get("replace") or "")[:MAX_TEXT], "why": str(item.get("why") or "")[:MAX_TEXT],
                    "where": where, "regex": item.get("regex") is True, "case": item.get("case") is True}
            try:
                pattern_of(rule)
            except ValueError:
                continue
            out.append(rule)
    return out


def is_dialogue(text):
    return bool(DIALOGUE.match(text))


class Rules:
    """Las reglas en vigor. names: los nombres de la serie (glosario, personajes, diccionario): lo que LanguageTool marque
    justo en uno no es un fallo."""

    def __init__(self, *lists, names=(), context=True):
        items = [i for raw in lists for i in clean(raw)]
        self.own = [(pattern_of(i), i) for i in items if "find" in i]
        self.off = {(i["rule"], i["where"]) for i in items if "rule" in i}
        self.names = {word.casefold() for name in names for word in str(name).split() if len(word) > 1} | {str(n).casefold() for n in names}
        self.context = context
        self.key = repr((items, sorted(self.names), context))  # para recordar los avisos mientras no cambien

    def _place(self, text):
        return {"todo", "diálogos" if is_dialogue(text) else "narración"}

    def apply(self, text, rows):
        """Los fallos de un párrafo: los guardados menos las excepciones y los nombres, y los de las reglas propias. rows None:
        LanguageTool aún no lo ha visto, y solo valen las propias."""
        place, out = self._place(text), []
        for row in rows or ():
            if any((row[4], where) in self.off for where in place):
                continue
            if text[row[0]:row[0] + row[1]].strip(" «»“”\"'.,;:").casefold() in self.names:
                continue
            out.append(row)
        for found, rule in self.own:
            if rule["where"] not in place:
                continue
            for m in found.finditer(text):
                try:
                    new = m.expand(rule["replace"]) if rule["regex"] else rule["replace"]
                except (re.error, IndexError):
                    new = ""
                if m[0][:1].isupper() and new[:1].islower() and not rule["case"]:
                    new = new[:1].upper() + new[1:]
                if m[0] and new != m[0]:
                    out.append([m.start(), len(m[0]), rule["why"] or f"Regla propia: «{rule['find']}».", [new] if new else [],
                                "PROPIA", "GRAMMAR"])
        if self.context and rows is not None:
            out += [row for row in between(text) if not any((row[4], where) in self.off for where in place)]
        return sorted(out, key=lambda row: row[0])


def between(text):
    """Lo que solo se ve leyendo una frase con la siguiente: dos tratamientos a la misma persona en un diálogo y una frase
    escrita dos veces seguidas."""
    out = []
    if is_dialogue(text) and (formal := FORMAL.search(text)) and (familiar := FAMILIAR.search(text)):
        later = max(formal, familiar, key=lambda m: m.start())
        first = min(formal, familiar, key=lambda m: m.start())
        out.append([later.start(), len(later[0]), f"El personaje trata de «{first[0]}» y de «{later[0]}» en la misma intervención: comprueba "
                    "si habla con la misma persona.", [], "CONTEXTO_TRATO", "STYLE"])
    before = None
    for m in SENTENCE.finditer(text):
        said = " ".join(m[0].split()).casefold()
        if said == before and len(said.split()) > 3:
            start = m.start() + len(m[0]) - len(m[0].lstrip())
            out.append([start, m.end() - start, "La misma frase está escrita dos veces seguidas.", [], "CONTEXTO_REPETIDA", "STYLE"])
        before = said
    return out
