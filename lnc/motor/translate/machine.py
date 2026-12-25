"""El glosario y los nombres de la serie en los motores que no los entienden (services). Traducen por su cuenta y luego se
les pide otra vez solo el párrafo que no los respeta, con el término ya puesto en la frase."""
import difflib
import re

from lnc.motor.quality import _opening_marks, known

from . import services
from .checks import _name_like, _term_cases, alike, places, unused
from .segments import CJK, _fix
from .services import CLOSE, OPEN
from .transport import TranslateCancelled, TranslateError

SEVERAL = re.compile(r"[/|()\[\];,]")  # «Ama / Señora» o «Rey (título)» guían a una IA, pero no se pueden poner tal cual

_forms = {}  # (motor, origen, destino, nombre) -> cómo lo escribe él a veces: «Jorge» por «George». Se aprende una vez


def _common(a, b, dst):
    """b en minúscula, para que el motor lo tome por un nombre común y le dé su artículo y su género: con «Espada Santa»,
    Google pone «El Espada Santa era pesado». Una palabra sola puede ser el nombre de alguien («Leon», «León»)."""
    if dst != "es" or _name_like(a, b):
        return b
    return " ".join(w.lower() if known(w.lower()) else w for w in b.split())


def _put(text, terms, forms, protect):
    """text con los términos de forms ({original: cómo queda}) ya traducidos; terms: todos, para no tocar «Witch» dentro de
    «Witch Cult». Entre marcas, lo que el motor no debe cambiar: lo que se queda igual y, con protect, todo."""
    out, last = [], 0
    tags = [m.span() for m in re.finditer(r"<[^>]+>", text)]  # con el término «B», «<b>» no es una mención
    for start, end, term in places(text, terms):
        if any(a <= start < b for a, b in tags):
            continue
        form = forms.get(term, text[start:end])
        out += [text[last:start], OPEN + form + CLOSE if term in forms and (protect or form == term) else form]
        last = end
    return "".join(out) + text[last:]


def _learn(name, first, again):
    """Cómo escribió el motor name en first, comparado con again, donde no podía tocarlo; "" si no se ve."""
    old, new = (re.findall(r"[^\W\d_]+", t) for t in (first, again))
    for op, i, j, k, m in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "replace" and j - i == m - k and name in new[k:m]:
            form = old[i + new[k:m].index(name)]
            if form[0].isupper() and alike(name, form):
                return form
    return ""


def machine(kind, texts, src, dst, api_key="", context=(), glossary=(), names=()):
    """Traduce texts con un motor que no es una IA. names: los nombres que se quedan como en el original. Al repetir, el
    término va primero sin proteger, que así concuerda y lleva su artículo («Se unió a la Secta de la Bruja»), y protegido
    si el motor lo cambia. Un fallo al repetir deja la primera traducción."""
    pairs = [(a, b) for a, b in glossary if a and b and a != b and not SEVERAL.search(b)]
    taken = {a for a, _ in glossary}
    same = list(dict.fromkeys([*(a for a, b in glossary if a and a == b), *(n for n in names if n not in taken)]))
    terms = _term_cases(pairs, same)

    def lost(n, text):
        return unused(texts[n], _fix(texts[n], text), pairs, same)

    def renamed(n, text):
        """text con sus nombres bien donde el motor puso una forma suya ya conocida."""
        for name in same:
            form = _forms.get((kind, src, dst, name))
            if form and name in texts[n] and form not in texts[n]:
                text = re.sub(rf"(?<!\w){re.escape(form)}(?!\w)", lambda _, name=name: name, text)
        return text

    def cased(n, text):
        """La repetición, con los términos escritos como en el glosario y el signo de apertura que se pierde al empezar por uno."""
        for a, b in wanted[n]:
            if (low := _common(a, b, dst)) != b:
                text = re.sub(rf"(?<!\w){re.escape(low)}(?!\w)",
                              lambda m, b=b: b if b[0].isupper() else m[0][0] + b[1:], text, flags=re.I)
        return _opening_marks(text) if dst == "es" else text

    def untranslated(n, text):
        """Qué parte del original sigue en text, sin contar los términos."""
        rest = _put(texts[n], terms, dict.fromkeys(terms, " "), False)
        words = set(re.findall(rf"[^\W\d_]{{4,}}|{CJK.pattern}{{2,}}", rest))
        return sum(w in text for w in words) / max(1, len(words))

    out, heard = services.ask(kind, texts, src, dst, api_key, context)
    out = [renamed(n, text) for n, text in enumerate(out)]
    wanted = {n: found for n, text in enumerate(out) if (found := lost(n, text))}
    for protect in (False, True):
        todo = [n for n in wanted if lost(n, out[n])]
        if not todo:
            break
        sent = [_put(texts[n], terms, {a: b if protect else _common(a, b, dst) for a, b in wanted[n]}, protect) for n in todo]
        try:  # con el idioma ya oído: una frase corta con el término en español pasaría por español y volvería tal cual
            again, _ = services.ask(kind, sent, heard, dst, api_key, context)
        except TranslateCancelled:
            raise
        except TranslateError:
            break
        again = {n: cased(n, text) for n, text in zip(todo, again)}
        for n, text in again.items():
            for name in {a for a, b in wanted[n] if a == b}:
                if (form := _learn(name, out[n], text)) and form not in texts[n]:
                    _forms[kind, src, dst, name] = form
        out = [renamed(n, text) for n, text in enumerate(out)]
        for n in todo:
            if len(lost(n, again[n])) < len(lost(n, out[n])) and untranslated(n, again[n]) <= untranslated(n, out[n]) + 0.3:
                out[n] = again[n]
    return out
