"""Lo que otros tomos de la serie ya decidieron y sirve para traducir este: cómo se traduce cada término, cómo se escribe
cada nombre y cómo es cada personaje. Manda lo que se corrigió a mano en un párrafo; después, lo decidido en este tomo, lo
decidido en la serie y, al final, lo que propuso la IA y nadie confirmó. De los tomos posteriores no entra nada: una nota
suya («en realidad es la princesa») cambiaría el género o el trato y destriparía la historia. En un tomo sin número no se
sabe cuáles son: solo cuentan los términos y nombres que salen en su texto."""
import dataclasses
import re

from lnc.motor import series
from lnc.motor.series.canon import notes_of
from lnc.motor.series import bible
from lnc.motor.series.cards import PROPOSED, aliases, merge_cards, with_state

from .segments import CJK

MANY = 40  # nombres y personajes que se enseñan a la IA como mucho: van en cada petición


@dataclasses.dataclass(frozen=True)
class SeriesTerms:
    """Lo de la serie para un texto. pairs: ((original, traducción, tomo)…) de sus glosarios de traducción; people:
    ((personaje, nota, tomo)…); names: nombres y términos como los escriben los tomos en el idioma de destino; kept: los
    que este original ya escribe igual (la IA los deja como están; a Google y DeepL hay que decírselo); numbered: falso si
    el tomo no tiene número; cards: las fichas (series.cards) de esos tomos; guesses: los términos y personajes que en la
    serie solo son propuestas de la IA."""
    pairs: tuple = ()
    people: tuple = ()
    names: tuple = ()
    kept: tuple = ()
    numbered: bool = True
    cards: dict = dataclasses.field(default_factory=dict)
    guesses: frozenset = frozenset()
    facts: tuple = ()

    def new_pairs(self, own):
        """Los términos sobre los que el glosario del tomo ([[original, traducción]]) no dice nada."""
        have = {a.strip().casefold() for a, _ in own}
        return [p for p in self.pairs if p[0].casefold() not in have]

    def new_people(self, own):
        """Los personajes que no están en las notas del tomo («Nombre: nota», una por línea)."""
        return [p for p in self.people if not re.search(rf"^\s*{re.escape(p[0])}\s*:", own, re.M | re.I)]

    def conflicts(self, own):
        """{original: (cómo se traduce en otro tomo, tomo)} de los términos del glosario del tomo que la serie dice distinto."""
        mine = {a.strip().casefold(): (a, b) for a, b in own}
        return {mine[a.casefold()][0]: (b, volume) for a, b, volume in self.pairs
                if a.casefold() in mine and mine[a.casefold()][1].strip() != b}

    def _decided(self, found, cards, part):
        """Lo que la serie tiene decidido de found, {nombre: valor}, y en este tomo es solo una propuesta de la IA."""
        mine = with_state(cards, part, PROPOSED)
        return {a.casefold(): b for a, b, _ in found if a.casefold() in mine and a.casefold() not in self.guesses}

    def glossary(self, own, cards=None):
        """El glosario con el que se traduce: el del tomo y, detrás, lo que solo dice la serie; y los otros nombres de cada
        término, que se traducen igual. cards: las fichas del tomo. Lo que en otro tomo es solo una propuesta no entra."""
        decided, known = self._decided(self.pairs, cards, "terms"), merge_cards(cards, self.cards).get("terms", {})
        out = [[a, decided.get(a.strip().casefold(), b)] for a, b in own] + [[a, b] for a, b, _ in self.new_pairs(own) if a.casefold() not in self.guesses]
        have = {a.strip().casefold() for a, _ in out}
        return out + [[other, b] for a, b in out for other in aliases(known.get(a.strip(), {})) if other.casefold() not in have]

    def notes(self, own, cards=None):
        """Las notas con las que se traduce: las del tomo y, detrás, los personajes que solo conoce la serie, con lo que dicen
        sus fichas. cards: las del tomo."""
        decided, known = self._decided(self.people, cards, "people"), merge_cards(cards, self.cards).get("people", {})
        lines = []
        for line in filter(str.strip, own.splitlines()):
            person = notes_of(line)
            if person:
                name, note = person[0]
                agreed = decided.get(name.casefold(), "")
                line = f"{name}: {_told(known.pop(name, {}), agreed if agreed not in note else note)}"
            lines.append(line.strip())
        lines += [f"{a}: {_told(known.pop(a, {}), b)}" for a, b, _ in self.new_people(own) if a.casefold() not in self.guesses]
        lines += [f"{name}: {_told(card)}" for name, card in known.items() if set(card) - {"state"} and name.casefold() not in self.guesses]
        kinds = merge_cards(cards, self.cards).get("terms", {}).items()
        return "\n".join(lines + [f"{name}: {card['kind']}" for name, card in kinds
                                  if card.get("kind") and name.casefold() not in self.guesses] + list(self.facts))

    def called(self, cards=None):
        """[(otro nombre, personaje)] de las fichas: para saber que un personaje sale aunque lo llamen de otra forma."""
        return [(other, name) for name, card in merge_cards(cards, self.cards).get("people", {}).items() for other in aliases(card)]


def _told(card, note=""):
    """Una ficha de personaje y su nota en una línea."""
    return "; ".join(filter(None, [
        card.get("gender"), card.get("manner") and f"trato: {card['manner']}",
        card.get("aliases") and f"también se le llama: {card['aliases']}",
        card.get("relations") and f"relaciones: {card['relations']}", note]))


def _settled(digests):
    """(digests, nombres que siguen siendo solo una propuesta). Lo que la IA propuso en un tomo y nadie confirmó no cuenta si
    otro tomo lo tiene decidido."""
    def names(d, part):
        said = d["vocab"]["tr_glossary"] if part == "terms" else notes_of(d["vocab"]["tr_notes"])
        return {a.strip().casefold() for a, _ in said}

    out, guesses = dict(digests), set()
    for part in ("terms", "people"):
        guess = {k: with_state(d["vocab"].get("tr_cards"), part, PROPOSED) for k, d in digests.items()}
        decided = set().union(*(names(d, part) - guess[k] for k, d in digests.items()))
        guesses |= set().union(*guess.values()) - decided
        for k, drop in guess.items():
            if drop & decided:
                vocab = dict(out[k]["vocab"])
                if part == "terms":
                    vocab["tr_glossary"] = [p for p in vocab["tr_glossary"] if p[0].strip().casefold() not in drop & decided]
                else:
                    vocab["tr_notes"] = "\n".join(line for line in vocab["tr_notes"].splitlines()
                                                  if not any(a.casefold() in drop & decided for a, _ in notes_of(line)))
                out[k] = {**out[k], "vocab": vocab}
    return out, frozenset(guesses)


def from_series(record, path, volume, text, dst):
    """SeriesTerms de la serie record (None si no hay) para traducir text, del tomo path, al idioma dst. volume: el número
    del tomo, hasta el que se cuenta."""
    if record is None:
        return SeriesTerms()
    last = series.volume_number(volume)
    numbered = last is not None
    later = {series.path_key(ref.path) for ref in record.volumes if numbered and (ref.number is None or ref.number > last)}

    # sin este tomo: lo suyo lo tiene la ventana, al día
    others, guesses = _settled({k: d for k, d in record.digests.items() if k != series.path_key(path) and k not in later})
    target = dst.split("-")[0].lower()
    ready = {k: d for k, d in others.items() if (d["meta"]["lang"] or "es").split("-")[0].lower() == target}

    def entries(digests):
        """El canon de digests hasta este tomo, o el de toda la serie si no tiene número."""
        return series.build_canon(dataclasses.replace(record, digests=digests), volume if numbered else None).entries

    def here(*forms):
        """Sale en el texto alguna de las formas, o una palabra suya («Natsuki» de «Natsuki Subaru»)."""
        return any(bible.appears(word, text) for form in forms for word in (form, *form.split()) if len(word) > 2 or word == form)

    known = entries(others)
    shared = known if ready == others else entries(ready)
    pairs = tuple((e.term, e.canonical, e.first_volume) for e in shared if e.source == "traduccion" and e.term in text)
    lower = set(re.findall(r"(?<![^\W\d_])[a-zà-ÿ]+(?![^\W\d_])", text))

    def stays(form):
        """El texto lo escribe igual, y no es una palabra corriente: «Will» y «Rose» salen también en minúscula."""
        return (form[:1].isupper() and form in text and (" " in form or form.lower() not in lower)
                and re.search(rf"(?<!\w){re.escape(form)}(?!\w)", text))

    kept = tuple(dict.fromkeys(form for e in shared if e.source != "traduccion" for form in (
        e.canonical, *(w for w in e.canonical.split() if e.kind == "personaje" and len(w) > 2)) if stays(form)))
    # un nombre romanizado no sale tal cual en el original japonés: no se descarta
    foreign = len(CJK.findall(text)) > len(text) / 3
    cards = {}
    for d in ready.values():
        cards = merge_cards(cards, d["vocab"].get("tr_cards"))
    cards = {part: {name: card for name, card in found.items() if here(name, *aliases(card)) or (foreign and part == "people")}
             for part, found in cards.items()}
    if not numbered:
        return SeriesTerms(pairs, kept=kept, numbered=False, cards={"terms": cards.get("terms", {})}, guesses=guesses)

    people = [(e.canonical, e.notes, e.first_volume) for e in known
              if e.notes and (foreign or here(e.canonical, e.term, *e.variants))]
    # Uno que sale igual en el original no hace falta aquí (la IA ya deja los nombres como están), ni un término del que se
    # sabe el original y en este texto no sale
    names = [e.canonical for e in shared if e.canonical not in text and e.term not in text and e.term.casefold() not in guesses
             and (e.source != "traduccion" or bool(CJK.search(e.term)) != foreign)]
    facts = bible.context(bible.earlier(record, path, volume), text)
    return SeriesTerms(pairs, tuple(people[:MANY]), tuple(names[:MANY]), kept, cards=cards, guesses=guesses, facts=facts)
