"""Ortografía, léxico y sugerencias del editor."""

import queue
import re
import threading

from lnc.motor import convert
from lnc.motor.quality.lemma import (
    _CLITIC,
    _ENDINGS,
    _FUTURE,
    _FUTURE_STEMS,
    _IRREGULAR,
    _LOOSE,
    _PLAIN,
    _STRONG,
    _STRONG_STEMS,
    _VERB_FORMS,
    _irregular_lemmas,
    _irregular_table,
    _is_infinitive,
    _load_thesaurus,
    _plural,
    _synonym_keys,
    match_case,
    synonyms,
    synonyms_title,
    verb_lemma,
)

__all__ = [
    "CJK",
    "WORD",
    "WORDS",
    "_CLITIC",
    "_ENDINGS",
    "_FUTURE",
    "_FUTURE_STEMS",
    "_IRREGULAR",
    "_LOOSE",
    "_PLAIN",
    "_STRONG",
    "_STRONG_STEMS",
    "_VERB_FORMS",
    "_irregular_lemmas",
    "_irregular_table",
    "_is_infinitive",
    "_load_thesaurus",
    "_plural",
    "_spell_server",
    "_synonym_keys",
    "match_case",
    "start_spell_process",
    "synonyms",
    "synonyms_title",
    "verb_lemma",
]


WORD = re.compile(r"\w+")  # como (?<!\w)palabra(?!\w): «abc1» no es «abc»


# Piezas que se comparan en «Mostrar cambios»: cada etiqueta entera (el código), cada letra de chino o japonés (no
# llevan espacios: una «palabra» era el párrafo entero), las demás palabras, cada signo y los espacios. El signo va
# aparte: con «atención.» de una pieza, escribir tras «atención» marcaba también la palabra de antes
CJK = "⺀-鿿豈-﫿＀-￯"
WORDS = re.compile(rf"<[^<>]*>|[{CJK}]|\w+|[^\w\s<]|\s+|<")


def _spell_server(requests, replies):
    """Hilo de ortografía del editor: el léxico de quality.spelling.correct, el mismo del informe de calidad.
    ("check", [palabras]) -> ("unknown", [las que no están]); ("suggest", palabra) -> ("suggestions",
    palabra, [sugerencias]); ("first", palabra): la misma, antes que las demás (clic derecho); ("reset",): el
    editor se cerró, se olvida lo pedido (el hilo sigue para el siguiente, App.spell_process); None termina.
    Las revisiones pasan antes que las sugerencias pendientes: lo que se escribe se subraya enseguida."""
    from lnc.motor.quality.spelling import correct
    pending, done, good = [], set(), set()  # good: las correctas, para sugerir
    while True:
        if not pending:
            pending.append(requests.get())
        while True:
            try:
                pending.append(requests.get_nowait())
            except queue.Empty:
                break
        if None in pending:
            return
        if ("reset",) in pending:  # lo de antes era del editor cerrado: sus sugerencias ya no hacen falta
            pending = pending[len(pending) - pending[::-1].index(("reset",)):]
            done.clear()
            good.clear()
        for _, words in [r for r in pending if r[0] == "check"]:
            unknown = [w for w in words if not correct(w)]
            good.update(set(words) - set(unknown))
            replies.put(("unknown", unknown))
        firsts = [r[1] for r in pending if r[0] == "first"]
        pending = [("suggest", w) for w in reversed(firsts)] + [r for r in pending if r[0] == "suggest"]
        pending = [r for n, r in enumerate(pending) if r[1] not in done and r not in pending[:n]]
        if pending:
            word = pending.pop(0)[1]
            done.add(word)
            replies.put(("suggestions", word, convert.spell_suggestions(word, good)))


def start_spell_process():
    """(peticiones, respuestas, hilo) de _spell_server, o None si no arranca: el editor sigue sin él. Un hilo y no
    un proceso: el léxico carga en 0,4 s y mira cada palabra en microsegundos; el proceso con Hunspell tardaba
    6-8 s en arrancar (importar convert y cargar spylls)."""
    try:
        requests, replies = queue.Queue(), queue.Queue()
        thread = threading.Thread(target=_spell_server, args=(requests, replies), daemon=True, name="ortografía")
        thread.start()
        return requests, replies, thread
    except Exception:
        return None
