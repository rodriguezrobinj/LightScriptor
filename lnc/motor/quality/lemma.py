"""Lematizador verbal sencillo y tesauro de sinónimos en español para el motor de calidad y el editor."""

import re

from lnc.motor.convert import language
from lnc.motor.convert.memo import _memo


_PAREN = re.compile(r"\s*\(.*?\)")
_thesaurus = None  # {palabra en minúsculas: [[sinónimos de cada acepción]]}, leído la primera vez que se pide


def _load_thesaurus():
    """{palabra en minúsculas: [[sinónimos de cada acepción]]} del tesauro, leído la primera vez."""
    global _thesaurus
    if _thesaurus is None:
        data = {}  # se publica entero al final: otro hilo (el del informe) no ve uno a medias
        try:
            lines = (language.SPELL_DIR / "th_es_v2.dat").read_text(encoding="latin-1").splitlines()
        except OSError:
            lines = []  # sin el archivo, sin sinónimos: el motor y el editor siguen sin él
        i = 1  # la primera línea es la codificación
        while i < len(lines):
            head, _, count = lines[i].partition("|")
            n = int(count) if count.isdigit() else 0
            found = data.setdefault(head.lower(), [])
            for line in lines[i + 1:i + 1 + n]:
                # «necio (fig.)»; la regex solo donde hay paréntesis: aplicada a todas, la carga tardaba ~1 s
                found.append([(_PAREN.sub("", w) if "(" in w else w).strip() for w in line.split("|")[1:]])
            i += 1 + n
        _thesaurus = data
    return _thesaurus


# Terminaciones de los verbos regulares -> infinitivos que se prueban (el tesauro solo trae infinitivos)
_VERB_FORMS = (
    ("ando ado ada ados adas aba abas ábamos abais aban aste asteis aron ara aras áramos arais aran ase ases "
     "ásemos aseis asen é ó as a an amos áis", ("ar",)),
    ("iendo yendo ido ida idos idas ía ías íamos íais ían í iste ió imos isteis ieron yó yeron iera ieras iéramos "
     "ierais ieran iese ieses iésemos ieseis iesen ís", ("er", "ir")),
    ("o e es en emos éis", ("ar", "er", "ir")),
    ("a as an amos áis", ("er", "ir")),  # subjuntivo de -er/-ir («vivamos»), igual que el presente de -ar
)
_ENDINGS = sorted(((e, infs) for forms, infs in _VERB_FORMS for e in forms.split()), key=lambda x: -len(x[0]))
_FUTURE = ("é", "ás", "á", "emos", "éis", "án", "ía", "ías", "íamos", "íais", "ían")  # tras el infinitivo: «mirará»
_CLITIC = re.compile(r"(?:me|te|se|nos|os)?(?:lo|la|los|las|le|les)$|(?:me|te|se|nos)$")  # «mirándola», «sentarse»
_PLAIN = str.maketrans("áéíóú", "aeiou")
# Cambios de raíz que se deshacen al buscar el infinitivo: (patrón, cambio, ¿solo verbos en -ir?)
_STEM_CHANGES = [(re.compile(p), to, only_ir) for p, to, only_ir in (
    (r"ie(?=[^aeiou]*$)", "e", False), (r"ue(?=[^aeiou]*$)", "o", False), (r"i(?=[^aeiou]*$)", "e", True),
    (r"u(?=[^aeiou]*$)", "o", True), (r"qu$", "c", False), (r"gu$", "g", False), (r"c$", "z", False))]

# Irregulares más usados al narrar, que las terminaciones no sacan. Pretérito fuerte: raíz + _STRONG
# («dij» + «eron» tras j); futuro y condicional: raíz + _FUTURE; el resto, formas sueltas
_STRONG = "e iste o imos isteis ieron iera ieras iéramos ierais ieran iese ieses iésemos ieseis iesen"
_STRONG_STEMS = {"dij": "decir", "hic": "hacer", "tuv": "tener", "estuv": "estar", "anduv": "andar", "pus": "poner",
                 "pud": "poder", "sup": "saber", "vin": "venir", "quis": "querer", "traj": "traer", "cup": "caber",
                 "hub": "haber", "conduj": "conducir", "produj": "producir", "traduj": "traducir",
                 "obtuv": "obtener", "mantuv": "mantener", "detuv": "detener", "propus": "proponer"}
_FUTURE_STEMS = {"dir": "decir", "har": "hacer", "tendr": "tener", "pondr": "poner", "vendr": "venir",
                 "saldr": "salir", "podr": "poder", "sabr": "saber", "querr": "querer", "habr": "haber",
                 "cabr": "caber", "valdr": "valer"}
_LOOSE = {
    "ser": "soy eres es somos sois son era eras éramos erais eran sea seas sean seamos sido siendo",
    "ir": "voy vas va vamos vais van iba ibas íbamos ibais iban yendo ido vaya vayas vayamos vayan",
    "ser ir": "fui fuiste fue fuimos fuisteis fueron fuera fueras fuéramos fuerais fueran fuese fueses fuesen",
    "estar": "estoy está estás están esté estés estén",
    "dar": "doy da das dan di diste dio dimos disteis dieron diera dieras dieran diese diesen dé den",
    "ver": "veo ves ve vemos veis ven veía veías veíamos veíais veían vi viste vio vimos visteis vieron viera "
           "vieras vieran viese viesen visto vea veas vean veamos viendo",
    "hacer": "hago hizo hecho haga hagas hagan hagamos",
    "decir": "digo dice dices dicen dicho diga digas digan digamos",
    "tener": "tengo tenga tengas tengan tengamos tienes tiene tienen",
    "poner": "pongo ponga pongas pongan puesto", "venir": "vengo venga vengas vengan", "salir": "salgo salga salgan",
    "saber": "sé sepa sepas sepan sepamos", "traer": "traigo traiga traigan",
    "caer": "caigo caiga caigan cayó cayeron cayera cayendo", "oír": "oigo oiga oye oyes oyen oí oyó oyeron oído "
                                                                 "oía oían oyendo",
    "leer": "leyó leyeron leído leyera", "creer": "creyó creyeron creído creyera",
    "volver": "vuelto", "devolver": "devuelto", "resolver": "resuelto", "escribir": "escrito", "abrir": "abierto",
    "cubrir": "cubierto", "descubrir": "descubierto", "morir": "muerto", "romper": "roto",
}


def _irregular_table():
    """{forma: (infinitivos,)} de los irregulares de arriba."""
    table = {}
    for stem, inf in _STRONG_STEMS.items():
        for end in _STRONG.split():
            table[stem + (end[1:] if stem.endswith("j") and end.startswith("ie") else end)] = (inf,)  # «dijeron»
    table["hizo"] = ("hacer",)
    for stem, inf in _FUTURE_STEMS.items():
        for end in _FUTURE:
            table[stem + end] = (inf,)
    for infs, forms in _LOOSE.items():
        for form in forms.split():
            table[form] = tuple(infs.split())
    return table


_IRREGULAR = _irregular_table()


def _irregular_lemmas(word):
    """Infinitivos de una forma irregular que estén en el tesauro: («ser», «ir») para «fue», () si no es una."""
    thesaurus = _load_thesaurus()
    return tuple(inf for inf in _IRREGULAR.get(word.lower(), ()) if inf in thesaurus)


def verb_lemma(word):
    """Infinitivo de una forma verbal que no está en el tesauro («corría» → «correr», «susurraron» →
    «susurrar», «mirándola» → «mirar», «pidió» → «pedir», «dijo» → «decir»), o "" si no se halla o si
    puede ser de dos («fue»: «ser» o «ir»; _irregular_lemmas da los dos).
    shortcut: regulares, cambios de raíz (e→ie/i, o→ue/u, c→qu, g→gu, z→c) y ~40 irregulares frecuentes de
    _IRREGULAR; los demás irregulares saldrían con el lematizador de Hunspell."""
    thesaurus, low = _load_thesaurus(), word.lower()
    if low in thesaurus:
        return ""
    if low in _IRREGULAR:
        found = _irregular_lemmas(low)
        return found[0] if len(found) == 1 else ""
    bases = [low] + [low[:m.start()].translate(_PLAIN) for m in [_CLITIC.search(low)] if m and m.start() >= 3]
    for base in bases:
        if base in thesaurus and base.endswith(("ar", "er", "ir")):  # «sentarse» → «sentar»
            return base
        for end in _FUTURE:
            if base.endswith(end) and base[:-len(end)] in thesaurus and base[:-len(end)].endswith(("ar", "er", "ir")):
                return base[:-len(end)]
        # Los de la terminación más larga que casa; si salen dos («vivamos»: vivar o vivir), no se sabe cuál es
        found, length = set(), 0
        for end, infs in _ENDINGS:
            stem = base[:-len(end)]
            if found and len(end) < length:
                break
            if not base.endswith(end) or len(stem) < 2:
                continue
            # (raíz, infinitivos que admite): e→i y o→u solo pasan en los de -ir («pidió» es «pedir», no «peder»)
            ir = tuple(i for i in infs if i == "ir")
            stems = [(stem, infs)] + [(rx.sub(to, stem), ir if only_ir else infs) for rx, to, only_ir in _STEM_CHANGES]
            hits = {root + inf for root, allowed in stems for inf in allowed if root + inf in thesaurus}
            if hits:
                found, length = found | hits, len(end)
        if found:
            return found.pop() if len(found) == 1 else ""
    return ""


@_memo  # los ecos lo piden por cada palabra del libro y las palabras se repiten mucho
def _verb_root(word):
    """Raíz verbal (infinitivo) de word si es verbo inequívoco y no sustantivo/adjetivo del tesauro, o "".
    Incluye infinitivos presentes en el tesauro («correr» → «correr») y excluye plurales/femeninos de nombres
    como «casas» (cuyo singular «casa» está en el tesauro)."""
    thesaurus, low = _load_thesaurus(), word.lower()
    if low in thesaurus:
        if low.endswith(("ar", "er", "ir", "ír")) and any(
            2 * sum(_is_infinitive(x) for x in sense) > len(sense) for sense in thesaurus[low]
        ):
            return low
        return ""
    tries = [low[:-2], low[:-1]] if low.endswith("es") else [low[:-1]] if low.endswith("s") else []
    tries += [k[:-1] + "o" for k in [low] + tries if k.endswith("a")]
    if any(thesaurus.get(key) for key in tries):
        return ""
    return verb_lemma(low)


def _synonym_keys(word):
    """([(lema, ¿plural?, ¿femenino?)] que se buscan en el tesauro, (infinitivos,) si es un verbo conjugado o ())."""
    thesaurus, low = _load_thesaurus(), word.lower()
    # lo hallado vuelve a la forma de word («casas» → «hogares», «bonita» → «linda»)
    tries = [(low, False, False)] + ([(low[:-2], True, False), (low[:-1], True, False)] if low.endswith("es")
                                     else [(low[:-1], True, False)] if low.endswith("s") else [])
    tries += [(key[:-1] + "o", plural, True) for key, plural, _ in tries if key.endswith("a")]
    if not any(thesaurus.get(key) for key, _, _ in tries):
        lemmas = (low not in thesaurus and _irregular_lemmas(low)) or tuple(filter(None, [verb_lemma(word)]))
        if lemmas:
            return [(lemma, False, False) for lemma in lemmas], lemmas
    return tries, ()


def synonyms_title(word):
    """Título del submenú: «Sinónimos de «correr»» si salen los del infinitivo de un verbo conjugado, «Sinónimos
    de «ser» o «ir»» si puede ser de dos."""
    lemmas = _synonym_keys(word)[1]
    return "Sinónimos de " + " o ".join(f"«{lemma}»" for lemma in lemmas) if lemmas else "Sinónimos"


def synonyms(word, limit=12):
    """Sinónimos de word del tesauro de LibreOffice (OpenThesaurus-es, dict/th_es_v2.dat), sin repetir ni la
    propia palabra, alternando sus acepciones («casa»: vivienda, hogar, edificio…) para que las 12 no sean de
    una sola. El tesauro solo trae lemas: si no está, se prueba el singular, el masculino y el infinitivo
    (verb_lemma: los de un verbo conjugado salen en infinitivo)."""
    thesaurus = _load_thesaurus()
    low, (tries, lemmas) = word.lower(), _synonym_keys(word)
    found = []
    for key, plural, feminine in tries:
        senses, out = thesaurus.get(key, []), []
        if lemmas:  # de un verbo conjugado, solo acepciones de verbo: «ser» trae «anatomía», «poder» «facultad»
            senses = [s for s in senses if 2 * sum(_is_infinitive(w) for w in s) > len(s)]
        for n in range(max(map(len, senses), default=0)):
            for w in (sense[n] for sense in senses if n < len(sense)):
                if " " not in w:  # una locución («en seguida») no se declina
                    w = w[:-1] + "a" if feminine and w.endswith("o") else w
                    w = _plural(w) if plural and w else w
                if w and w.lower() not in (low, key) and w not in out:
                    out.append(w)
        if out:
            found.append(out)
            if len(lemmas) < 2:  # las demás claves eran alternativas a esta; los dos infinitivos de «fue», no
                break
    # Alternando listas: con «ser» o «ir» salen de los dos
    out = []
    for n in range(max(map(len, found), default=0)):
        out += [words[n] for words in found if n < len(words) and words[n] not in out]
    return out[:limit]


def _is_infinitive(phrase):
    """¿Empieza por un infinitivo («acudir», «dirigirse», «darse cuenta»)? El tesauro no dice qué es cada palabra."""
    first = phrase.split()[0].lower() if phrase.split() else ""
    return first.endswith(("ar", "er", "ir", "ír", "arse", "erse", "irse", "írse"))


def _plural(word):
    """Plural español sencillo: «casa» → «casas», «hogar» → «hogares», «edificación» → «edificaciones»; lo que
    ya acaba en s o x («crisis») queda igual."""
    if word[-1] in "aeiouáéíóú":
        return word + "s"
    if word[-1] in "sx":
        return word
    if word[-1] == "z":  # «lápiz» → «lápices», no «lápizes»
        return word[:-1] + "ces"
    if len(word) > 1 and word[-2] in "áéíóú":  # la tilde de «-ción» se va al ganar una sílaba
        word = word[:-2] + "aeiou"["áéíóú".index(word[-2])] + word[-1]
    return word + "es"


def match_case(model, word):
    """word con las mayúsculas de model: «CASA» → «HOGAR», «Casa» → «Hogar»."""
    if model.isupper() and len(model) > 1:
        return word.upper()
    return word[:1].upper() + word[1:] if model[:1].isupper() else word
