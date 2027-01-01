"""Indicios de concordancia, tiempo y persona en frases alineadas del inglés al español."""
import re


# Solo el sujeto de la oración principal. «She found him tired» no dice que ella esté cansada.
FEMININE = "she|queen|princess|witch|sister|mother|daughter|girl|woman|wife|aunt|grandmother|maid|lady"
MASCULINE = "he|king|prince|brother|father|son|boy|man|husband|uncle|grandfather|lord"
SUBJECT = rf"(?:(?:the|my|your|his|her|our|their|a) )?(?:(?:old|young|little|older|younger) )?(?P<who>{FEMININE}|{MASCULINE})\b"
STATE = re.compile(rf"^{SUBJECT}(?: (?:is|was|looks?|looked|seems?|seemed|feels?|felt|will be)|['’]s)\b")
REPORT = r"(?:said|asked|whispered|replied|cried|shouted)\b"
SPEAKER = re.compile(rf"^(?P<before>{REPORT} )?{SUBJECT}(?(before)| {REPORT})")
ADJECTIVE = re.compile(
    r"^(?:(?:él|ella|yo|(?:(?:el|la|mi|su|tu) )?(?:(?:viejo|vieja|joven|pequeñ[oa]) )?\w+) )?"
    r"(?:no )?(?:estoy|soy|estaba|está|estuvo|estará|parece|parecía|era|es|fue|se sentía|se siente|me siento|me sentía) "
    r"(?:(?:muy|tan|algo|ya|aún|demasiado|completamente|más|un poco) )?"
    r"(?P<word>(?:cansad|agotad|list|sol|preparad|herid|asustad|enferm|content|preocupad|nervios|segur|enfadad|"
    r"sorprendid|encerrad|atrapad|perdid|dormid|despiert|confundid|muert|viv|orgullos|salv|ocupad|furios|decepcionad)[ao])\b")
PAST = re.compile(r"^(?:i|you|we|they|he|she|it|the \w+) (?:was|were|had|did|went|left|came|saw|met|took|"
                  r"lost|gave|said|told|found|knew|made|felt|wrote|ran|won|died|[a-z]{3,}ed)\b")
FUTURE = re.compile(r"^(?:i|you|we|they|he|she|it|the \w+)(?: will|['’]ll| won['’]t)\b(?! have\b)")
# Evitar las subordinadas y la acotación del diálogo. «Te vi» tiene como sujeto «yo», no «tú».
PREDICATE = re.compile(r"^(?:(?P<subject>yo|tú|vos|usted|él|ella) )?(?:(?:no|nunca|ya|siempre|también) )?"
                       r"(?:(?:me|te|se|lo|la|le|les|los|las|nos|os) ){0,2}(?P<verb>\w+)\b")
FUTURE_ES = re.compile(r"(?:\w+[aei]r|ir|har|dir|vendr|saldr|tendr|podr|pondr|querr|sabr|habr)(?:é|ás|á|emos|éis|án)")
FIRST_PAST = re.compile(r"(?:\w{2,}[éí]|fui|hice|dije|puse|tuve|vi|di|vine|estuve|quise|pude|supe|traje)")
SECOND_PAST = re.compile(r"(?:\w+(?:aste|iste)|fuiste)")
PAST_ES = re.compile(r"(?:\w{2,}(?:ó|aron|ieron|aba[ns]?|ía[ns]?)|era[ns]?|fue|fueron|vio|dijo|hizo|vino|tuvo|pudo|hubo)")
COPULA = re.compile(r"^(?:i|you|we|they|he|she|it|the \w+) (am|is|are|was|were)\b")
PRESENT_BE = {"soy", "eres", "es", "somos", "son", "estoy", "estás", "está", "estamos", "están"}
PAST_BE = {"era", "eras", "éramos", "eran", "estaba", "estabas", "estábamos", "estaban", "estuve", "estuvo", "estuvieron"}


def _gender(english, spanish, tag):
    match = ADJECTIVE.match(spanish)
    if not match:
        return
    if re.match(r"^i(?: am|['’]m| was| feel| felt)\b", english) and tag:
        subject = SPEAKER.match(tag)
    else:
        subject = STATE.match(english)
    if not subject:
        return
    who = subject["who"]
    word = match["word"]
    if word == "solo" and not re.search(r"\b(?:alone|lonely)\b", english):
        return  # adverbio, por ejemplo «está solo de paso»
    if word.endswith("a") != bool(re.fullmatch(FEMININE, who)):
        return f"revisa el género de «{word}» para «{who}»"


def voice_hints(source, text):
    """Un solo parlamento y una oración principal. Sin inferir género por nombres ni exigir futuro cuando cabe presente."""
    plain = source.lower().lstrip('—“"« ')
    english, _, tag = plain.replace("”", '"').replace("»", '"').partition('"')
    spanish = text.lower().lstrip('—“"« ¿¡').partition("—")[0]
    if hint := _gender(english, spanish, tag.lstrip(" ,")):
        yield hint
    phrase = PREDICATE.match(spanish)
    if not phrase:
        return
    verb, subject = phrase["verb"], phrase["subject"]
    future = FUTURE_ES.fullmatch(verb)
    first = FIRST_PAST.fullmatch(verb) and not future and verb not in ("aquí", "así", "qué", "ahí", "allí", "porqué")
    second = SECOND_PAST.fullmatch(verb) and verb != "triste"
    if FUTURE.match(english) and not future and verb != "todavía" and (first or second or PAST_ES.fullmatch(verb)):
        yield f"el original habla del futuro y «{verb}» parece pasado"
    elif PAST.match(english) and future:
        yield f"el original habla del pasado y «{verb}» parece futuro"
    # El presente histórico es normal. Solo contrastarlo con el pasado si la frase fija el momento.
    elif (copula := COPULA.match(english)) and re.search(r"\b(?:now|today|yesterday|back then|last night|at that time)\b", english):
        if copula[1] in ("was", "were") and verb in PRESENT_BE:
            yield f"el original está en pasado y «{verb}» en presente"
        elif copula[1] in ("am", "is", "are") and verb in PAST_BE:
            yield f"el original está en presente y «{verb}» en pasado"
    as_first = first or verb in ("soy", "estoy", "voy", "tengo", "quiero", "puedo")
    as_second = second or verb in ("eres", "estás", "vas", "tienes", "quieres", "puedes")
    if re.match(r"you\b", english) and (subject == "yo" or not subject and as_first):
        yield "puede cambiar el interlocutor de «you» a «yo»"
    elif re.match(r"i\b", english) and (subject in ("tú", "vos", "usted") or not subject and as_second):
        yield "puede cambiar el interlocutor de «I» a «tú»"
