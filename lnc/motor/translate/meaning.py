"""Dudas de sentido de una traducción: lo que una comparación de letras no ve. Son para la persona que revisa, con el trozo
que las provoca; no paran nada ni vuelven a pedir el párrafo a la IA, porque una traducción libre también las da."""

import difflib
import functools
import math
import re
import unicodedata

from lnc.motor.convert.markup import TAGS

from .checks import NOTE

SCRIPTS = (("ja", re.compile("[\u3040-\u30ff]")), ("ko", re.compile("[\uac00-\ud7a3]")), ("zh", re.compile("[\u4e00-\u9fff]")))
ENGLISH = re.compile(r"\b(?:the|and|of|to|is|was|you|it|he|she|i|my|we|that|in|a|don|not)\b", re.I)

# Grupos de ideas que se excluyen: {grupo: {idea: (inglés, español, japonés)}}. Se avisa solo cuando una idea del original
# falta en la traducción y en su lugar aparece otra del mismo grupo que el original no nombra. Así «aunque» sin «although»
# no molesta, y «hermana» por «brother», sí. La cuarta, si la hay, son las formas españolas que valen como prueba del cambio.
SWAPS = {
    "parentesco": {
        "madre": (r"mother|mom|mum|mommy|mummy|mama", r"madre|mam[áa]|mami|padres", "母|ママ|お袋"),
        "padre": (r"father|dad|daddy|papa", r"padre|pap[áa]|papi", "父|パパ|親父"),
        "hermana": (r"sister|sis", r"herman(?:it)?as?|hermanos", "姉|妹"),
        "hermano": (r"brother|bro", r"hermanos?|hermanitos?", "兄|弟"),
        "hija": (r"daughters?", r"hij(?:it)?as?|hijos", "娘"),
        "hijo": (r"sons?", r"hijos?|hijitos?", "息子"),
        "abuela": (r"grandmother|grandma|granny", r"abuel(?:it)?as?", "祖母|おばあさん"),
        "abuelo": (r"grandfather|grandpa", r"abuel(?:it)?os?", "祖父|おじいさん"),
        "tía": (r"aunt|auntie", r"t[íi]as?|t[íi]os", "叔母|伯母"), "tío": (r"uncle", r"t[íi]os?", "叔父|伯父"),
        "prima": (r"cousins?", r"prim[ao]s?", "従兄弟|従姉妹|いとこ"),
        "sobrina": (r"nieces?", r"sobrinas?|sobrinos", "姪"), "sobrino": (r"nephews?", r"sobrinos?", "甥"),
        "esposa": (r"wife|bride", r"espos[ao]s?|mujer|novia", "妻|嫁"), "marido": (r"husband|groom", r"marido|espos[ao]s?|novio", "夫"),
    },
    "edad": {
        "mayor": (r"(?:older|elder|big)(?= (?:brother|sister|sibling|cousin))|eldest|oldest", r"mayor(?:es)?|grande", "兄|姉"),
        "menor": (r"(?:younger|little|baby)(?= (?:brother|sister|sibling|cousin))|youngest",
                  r"menor(?:es)?|peque\w+|herman[ia]t[ao]s?", "弟|妹"),
    },
    "tiempo": {
        "segundo": (r"seconds", r"segundos?", "秒"), "minuto": (r"minutes?", r"minutos?", "分間"),
        "hora": (r"hours?", r"horas?", "時間"), "día": (r"days?", r"d[íi]as?|jornadas?", "日間|日"),
        "semana": (r"weeks?|fortnight", r"semanas?|quince d[íi]as", "週間|週"),
        "mes": (r"months?", r"mes(?:es)?", "ヶ月|か月|カ月"),
        "año": (r"years?", r"años?|añit[oa]s?", "年間|年"), "siglo": (r"centur(?:y|ies)", r"siglos?", "世紀"),
    },
    "medida": {
        "milla": (r"miles?", r"millas?", "マイル"), "kilómetro": (r"kilomet(?:er|re)s?|km", r"kil[óo]metros?|km", "キロメートル"),
        "metro": (r"met(?:er|re)s?", r"metros?", "(?<!キロ)(?<!センチ)メートル"),
        "centímetro": (r"centimet(?:er|re)s?|cm", r"cent[íi]metros?|cm", "センチ"),
        "pie": (r"feet|foot(?= (?:tall|high|long|deep|wide))", r"pies?", "フィート"), "pulgada": (r"inch(?:es)?", r"pulgadas?", "インチ"),
        "yarda": (r"yards", r"yardas?", "ヤード"), "legua": (r"leagues", r"leguas?", "里"),
    },
    "peso": {
        "kilo": (r"kilograms?|kilos?|kg", r"kilos?|kilogramos?|kg", "キログラム"), "gramo": (r"grams?", r"gramos?", "(?<!キロ)グラム"),
        "libra": (r"pounds?|lbs?", r"libras?", "ポンド"), "onza": (r"ounces?", r"onzas?", "オンス"),
        "tonelada": (r"tons?|tonnes?", r"toneladas?", "トン"),
    },
    "moneda": {
        "yen": (r"yen", r"yen(?:es)?", "円"), "dólar": (r"dollars?|bucks", r"d[óo]lar(?:es)?", "ドル"),
        "euro": (r"euros?", r"euros?", "ユーロ"), "oro": (r"gold", r"oro|dorad[ao]s?", "金貨"),
        "plata": (r"silver", r"plata|platead[ao]s?", "銀貨"), "cobre": (r"copper", r"cobre", "銅貨"),
    },
    "enlace": {
        "causa": (r"because|since|therefore|thus|hence|why|as|due to|(?<=, )(?:so|for)",
                  r"porque|pues|ya que|puesto que|como|así que|por eso|por lo que|por (?:lo )?tanto|de modo que|debido|por culpa|gracias|"
                  r"entonces|conque|por qué|al", "から|ので", r"porque|ya que|puesto que|así que|por lo que"),
        "contraste": (r"but|however|yet|still|although|though|even|despite|in spite|while|instead|only|anyway|nevertheless|except|"
                      r"regardless|no matter",
                      r"pero|aun\w*|sino|sin embargo|no obstante|a pesar|pese|si bien|mientras|en cambio|mas|igual|y eso que",
                      "けれど|のに|ても|しかし|でも|だが|けど", r"pero|aunque|sin embargo|no obstante|a pesar de")},
    "orden": {
        "antes": (r"before|earlier|until|by the time|ago|prior", r"antes|hasta|previ\w+|hace|cuando", "前に|まで", r"antes de"),
        "después": (r"after|afterwards?|later|once|since|when|then", r"despu[ée]s|tras|luego|al|una vez|cuando|m[áa]s tarde|desde|hasta",
                    "後|から", r"despu[ée]s de")},
    "lado": {"izquierda": (r"left(?= (?:hand|side|arm|eye|leg|foot|shoulder|wrist|cheek|ear|door|corridor|path))|to the left",
                           r"izquierd[ao]s?|zurd[ao]", "左"),
             "derecha": (r"right(?= (?:hand|side|arm|eye|leg|foot|shoulder|wrist|cheek|ear|door|corridor|path))|to the right",
                         r"derech[ao]s?|diestr[ao]", "右")},
    "personaje": {name: (en, es, ja) for name, en, es, ja in (
        ("rey", r"kings?", r"rey(?:es)?", "王"), ("reina", r"queens?", r"reinas?", "女王|王妃"), ("príncipe", r"princes?", r"pr[íi]ncipes?", "王子"),
        ("princesa", r"princess(?:es)?", r"princesas?", "姫|王女"), ("caballero", r"knights?", r"caballer\w+", "騎士"),
        ("guardia", r"guards?|guardsmen", r"guardias?|guardi[áa]n\w*|escoltas?|centinelas?", "衛兵|門番"),
        ("mago", r"mages?|wizards?|sorcerers?|magicians?", r"mag[oa]s?|hechicer[oa]s?|brujos?", "魔法使い|魔術師|魔導師"),
        ("bruja", r"witch(?:es)?|sorceress(?:es)?", r"brujas?|hechiceras?|magas?", "魔女"), ("dragón", r"dragons?|wyrms?", r"drag[óo]n\w*", "竜|龍|ドラゴン"),
        ("demonio", r"demons?|devils?", r"demoni\w+|diabl\w+", "魔族|悪魔|魔王"), ("sacerdote", r"priest(?:s|ess|esses)?", r"sacerdot\w+|cura|cl[ée]rig\w+", "司祭|神官"),
        ("mercader", r"merchants?|traders?", r"mercader\w*|comerciantes?", "商人"), ("herrero", r"blacksmiths?|smiths?", r"herrer[oa]s?", "鍛冶"),
        ("mayordomo", r"butlers?", r"mayordomos?", "執事"), ("criada", r"maids?", r"criadas?|sirvientas?|doncellas?|maids?", "メイド|侍女"))},
    "color": {name: (en, es, ja) for name, en, es, ja in (
        ("rojo", r"red|crimson|scarlet", r"roj\w+|carmes[íi]\w*|escarlatas?|pelirroj\w+", "赤|紅"),
        ("azul", r"blue", r"azul\w*", "青"), ("verde", r"green", r"verd\w+", "緑"), ("negro", r"black", r"negr\w+", "黒"),
        ("blanco", r"white", r"blanc\w+|can[ao]s?", "白"), ("amarillo", r"yellow", r"amarill\w+", "黄色"))},
    "estado": {"vivo": (r"alive|living", r"viv\w+|vid[ao]s?", "生きて"), "muerto": (r"dead|corpses?", r"muert\w+|cad[áa]ver\w*", "死んで|死体")},
    "opuesto": {"abrir": (r"open(?:ed|s|ing)?", r"abr\w+|abiert\w+", "開け|開い"), "cerrar": (r"clos(?:ed?|es|ing)|shut", r"cerr\w+|cierr\w+", "閉め|閉じ")},
    "trueque": {"comprar": (r"buy|buys|bought|buying", r"compr\w+", "買"), "vender": (r"sell|sells|sold|selling", r"vend\w+", "売")},
    "honorífico": {h: (rf"(?<=-){h}", rf"(?<=-){h}", ja) for h, ja in (
        ("san", "さん"), ("chan", "ちゃん"), ("kun", "くん|君"), ("sama", "様"), ("senpai", "先輩"), ("sensei", "先生"))},
}

NEGATIVE_EN = re.compile(r"\b(?:not|never|no|none|nobody|nothing|nowhere|neither|nor|cannot|without)\b|n['’]t\b", re.I)
SOFT_EN = re.compile(r"\b(?:un\w{3,}|in\w{4,}|im\w{4,}|dis\w{4,}|fail\w*|doubt\w*|refus\w+|deny|denied|hardly|barely|scarcely|lack\w*|"
                     r"empty|unless|until|silen\w+|avoid\w*|stop\w*|instead|rather|miss\w*|ignor\w+|only|few|little|"
                     r"forget|forgot\w*|else|nothing but|far|last|worst|ever|other|anything|hard\w*|difficult|free|safe|\w+less|alone|gone)\b", re.I)
NEGATIVE_ES = re.compile(r"\b(?:no|nunca|jam[áa]s|nadie|nada|ning[úu]n\w*|ni|sin|tampoco)\b", re.I)
SOFT_ES = re.compile(r"\b(?:dud\w+|vac[íi]\w+|in\w{4,}|im\w{4,}|des\w{4,}|neg[óoa]\w*|nieg\w+|dej[óoa]\w*|silencio\w*|evit\w+|falt\w+|apenas|"
                     r"imposible|ignor\w+|olvid\w+|solo|s[óo]lo|salvo|excepto|menos|lejos|rechaz\w+|carec\w+|poco|hasta|en vez|"
                     r"en lugar|call\w+|perd\w+|ausen\w+)\b", re.I)
TAG_QUESTION = re.compile(r",\s*(?:\w+n['’]t (?:\w+)|right|no|verdad|eh|huh)\s*\?|¿(?:no|verdad)\?|not only|no solo|why (?:don['’]t|not)|por qu[ée] no|no way|not at all|en absoluto|ni hablar|de nada|"
                          r"no longer|ya no|no wonder|no doubt|sin duda|(?:can't|can’t|cannot|couldn't|couldn’t) (?:help but|help \w+ing)|(?:no (?:pud|pod|pued)\w+|sin poder) evitar\w*|no (?:pud|pod|pued)\w+ (?:sino|menos que)|no m[áa]s|"
                          r"^\W*no\b[,.!]", re.I)
UNSURE_EN = re.compile(r"\b(?:maybe|perhaps|probably|possibly|might|likely|supposedly|apparently)\b", re.I)
NEARLY_EN = re.compile(r"\b(?:almost|nearly)\b", re.I)
UNSURE_ES = re.compile(r"\b(?:quiz[áa]s?|tal vez|a lo mejor|acaso|probable\w*|posible\w*|puede|pueden|podr[íi]\w+|pudier\w+|pudies\w+|igual|"
                       r"seguramente|por lo visto|seg[úu]n|dic\w+ que|se ve que|al menos|capaz|supuest\w+|suponer|supongo|parec\w+|aparente\w*|al parecer|deb\w+ de|creo|cre[íi]a|\w+r[íi]an?|"
                       r"seguro que)\b", re.I)
SURE_ES = re.compile(r"\b(?:quiz[áa]s?|tal vez|a lo mejor)\b", re.I)
WONDER_EN = re.compile(r"\b(?:may|could|would|wonder\w*|if|seem\w*|guess\w*|suppos\w+|think|thought|must|should|chance|whether|as though|bet)\b", re.I)
NEARLY_ES = re.compile(r"\b(?:casi|pr[áa]cticamente|a punto|por poco|poco|falt\w+|cerca|apenas|a nada|rozando|prácticamente)\b", re.I)

UNITS_EN = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
            "eighteen nineteen").split()
TENS_EN = "twenty thirty forty fifty sixty seventy eighty ninety".split()
UNITS_ES = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete "
            "dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco veintiséis veintisiete "
            "veintiocho veintinueve").split()
TENS_ES = "treinta cuarenta cincuenta sesenta setenta ochenta noventa".split()
HUNDREDS_ES = ("cien ciento doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos novecientos").split()
ORDINALS_EN = "third fourth fifth sixth seventh eighth ninth tenth".split()
ORDINALS_ES = "tercer cuart quint sext séptim octav noven décim".split()
KANJI = {c: n for n, c in enumerate("〇一二三四五六七八九")}


@functools.lru_cache(maxsize=4096)
def _bare(word):
    return unicodedata.normalize("NFD", word.lower()).encode("ascii", "ignore").decode()


VALUES_EN = {w: n for n, w in enumerate(UNITS_EN)} | {w: 10 * n for n, w in enumerate(TENS_EN, 2)} | {
    "dozen": 12, "hundred": 100, "hundreds": 100, "thousand": 1000, "thousands": 1000, "million": 10 ** 6, "millions": 10 ** 6,
    "half": 0.5, "twice": 2, "couple": 2, "pair": 2, "both": 2} | {w: n for n, w in enumerate(ORDINALS_EN, 3)}
VALUES_ES = {_bare(w): n for n, w in enumerate(UNITS_ES)} | {_bare(w): 10 * n for n, w in enumerate(TENS_ES, 3)} | {
    w: 100 * max(1, n) for n, w in enumerate(HUNDREDS_ES)} | {
    "un": 1, "una": 1, "media": 0.5, "medio": 0.5, "docena": 12, "mil": 1000, "miles": 1000, "millon": 10 ** 6, "millones": 10 ** 6,
    "ambos": 2, "ambas": 2, "par": 2, "pareja": 2, "centenar": 100, "centenares": 100, "cientos": 100}
VALUES_ES |= {w[:-2] + "as": n for w, n in list(VALUES_ES.items()) if w.endswith("cientos") or w == "quinientos"}
VALUES_ES |= {_bare(w) + end: n for n, w in enumerate(ORDINALS_ES, 3) for end in ("", "o", "a", "os", "as")}
JOINING = {"and", "y", "a"}


def _spoken(text, values):
    """Los números de un texto, en cifras o en letras, como lista de valores: «twenty-five», «doscientos tres», «1.200»."""
    if not re.search(r"\d", text) and values.keys().isdisjoint(re.findall(r"[^\W\d_]+", _bare(text))):
        return []
    out, total, part, open_ = [], 0, 0, False

    def close():
        nonlocal total, part, open_
        if open_:
            out.append(total + part)
        total, part, open_ = 0, 0, False
    plain = re.sub(r"(?<=\d)[.,\s](?=\d{3}(?!\d))", "", text)
    for word in re.findall(r"\d+(?:[.,]\d+)?|[^\W\d_]+|[^\w\s-]", plain):
        if word[0].isdigit():
            close()
            out.append(float(word.replace(",", ".")))
            continue
        value = values.get(_bare(word))
        if value is None:
            if word.lower() not in ("and", "y"):
                close()
            continue
        if value >= 1000:
            total, part = total + max(1, part) * value, 0
        elif value == 100 and open_ and 0 < part < 10:
            part *= 100
        elif open_ and part and (part % 10 or value >= 10 and part % 100 or part < 10 or value >= 100):  # «dos, tres»: dos números
            close()
            part = value
        else:
            part += value
        open_ = True
    close()
    return out


def _japanese_numbers(text):
    text = unicodedata.normalize("NFKC", text)
    out = [float(n) for n in re.findall(r"\d+", text)]
    for run in re.findall("[〇一二三四五六七八九十百千万]+(?=[日年週月時分秒人本枚匹頭歳回つ個度円倍階名体振着冊台ヶか])", text):
        total = part = digit = 0
        for c in run:
            if c in KANJI:
                digit = KANJI[c]
            elif c == "万":
                total, part, digit = total + (part + digit or 1) * 10000, 0, 0
            else:
                part, digit = part + (digit or 1) * {"十": 10, "百": 100, "千": 1000}[c], 0
        out.append(total + part + digit)
    return out


# Cuánto vale cada unidad en la básica de su grupo: «20 miles» puede ser «32 kilómetros», pero no «20 kilómetros»
WORTH = {
    "tiempo": {"segundo": 1, "minuto": 60, "hora": 3600, "día": 86400, "semana": 604800, "mes": 2.63e6, "año": 3.156e7, "siglo": 3.156e9},
    "medida": {"milla": 1609, "kilómetro": 1000, "metro": 1, "centímetro": 0.01, "pie": 0.3048, "pulgada": 0.0254, "yarda": 0.9144,
               "legua": 4828},
    "peso": {"kilo": 1, "gramo": 0.001, "libra": 0.4536, "onza": 0.02835, "tonelada": 1000},
}


def numbers(source, text, src="en"):
    """(cantidades del original que faltan, las que solo están en la traducción)."""
    there = _japanese_numbers(source) if src == "ja" else _spoken(source, VALUES_EN)
    here = _spoken(text, VALUES_ES)
    return [n for n in there if n not in here], [n for n in here if n not in there]


def converted(source, text, src="en"):
    """El grupo de la unidad que la traducción convierte bien («20 miles», «32 kilómetros»), o None."""
    lost, new = numbers(source, text, src)
    for group, worth in WORTH.items():
        there, here = _ideas(group, source, text, src)
        for a in there - here:
            for b in here - there:
                for old in lost or [1]:
                    if any(abs(now * worth[b] - old * worth[a]) <= max(0.1 * old * worth[a], 0.5 * worth[b] * (now >= 2)) for now in new or [1]):
                        return group
    return None


@functools.lru_cache(maxsize=None)
def _patterns(group, src):
    column = 2 if src == "ja" else 0
    return {idea: tuple(re.compile(w if w is words[2] else rf"\b(?:{w})\b", re.I) for w in (words[column], words[1], (words + words[1:2])[3]))
            for idea, words in SWAPS[group].items()}


@functools.lru_cache(maxsize=None)
def _gate(group, src):
    """¿Nombra el original algo del grupo? Una sola búsqueda en lugar de una por idea."""
    return re.compile("|".join(f"(?:{theirs.pattern})" for theirs, _, _ in _patterns(group, src).values()), re.I)


def _ideas(group, source, text, src):
    """Las ideas de un grupo que nombra el original y las que nombra la traducción."""
    if not _gate(group, src).search(source):
        return set(), set()
    pats = _patterns(group, src).items()
    there = {idea for idea, (theirs, _, _) in pats if theirs.search(source)}
    return there, {idea for idea, (_, ours, _) in pats if ours.search(text)} if there else set()


def _swapped(source, text, src):
    """Las ideas cambiadas por otra de su grupo: [(grupo, la del original, la de la traducción)]."""
    out = []
    for group in SWAPS:
        if group in ("opuesto", "estado") and (NEGATIVE_EN.search(source) or NEGATIVE_ES.search(text)):
            continue  # «kept his mouth shut», «no abrió la boca»
        there, here = _ideas(group, source, text, src)
        lost, new = there - here, {i for i in here - there if _patterns(group, src)[i][2].search(text)}
        if lost and new:
            out.append((group, sorted(lost)[0], sorted(new)[0]))
    return out


# Un punto tras estas abreviaturas no acaba la frase
SHORT = r"(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bSt)(?<!\bSr)(?<!\bSra)(?<!\bSrta)(?<!\bUd)(?<!\bUds)(?<!\bvs)"
# Palabras de enlace con equivalente estable: su falta, con una frase corta, delata un trozo sin traducir
LINKS = [(re.compile(rf"\b(?:{en})\b", re.I), re.compile(rf"\b(?:{es})\b", re.I)) for en, es in (
    (r"when|whenever", r"cuando|al|mientras|una vez|en cuanto|tras|apenas|en el momento|cada vez|\w+ndo"),
    (r"while", r"mientras|\w+ndo|cuando|al|en tanto|aunque|rato"),
    (r"because|since", r"porque|pues|ya que|puesto que|como|debido|por\w*|desde|gracias"),
    (r"although|though|despite|in spite|but", r"aun\w*|pese|pesar|si bien|pero|sino|sin embargo|m[áa]s que|salvo|menos|solo|s[óo]lo"),
    (r"before|until", r"antes|hasta|previ\w+|ante|delante"), (r"after", r"despu[ée]s|tras|luego|al|cuando|una vez|m[áa]s tarde"),
    (r"if|unless", r"si|a menos|salvo|de haber|como|quien|cuando"), (r"without", r"sin|ni|no"),
    (r"with", r"con\w*|\w+ndo|de|a|en|junto|y"), (r"under|beneath|below", r"bajo|debajo|abajo|so"),
    (r"behind", r"detr[áa]s|tras|espaldas?|atr[áa]s"), (r"between|among|amid", r"entre|en medio|en mitad"),
    (r"in front", r"delante|frente|ante"), (r"on the other side|across", r"otro lado|otra punta|trav[ée]s|enfrente|cruz\w+|por|al otro"),
    (r"like", r"como|igual|parec\w+|cual|tipo|gust\w+|quer\w+|quier\w+|as[íi]"))]
# Al revés: formas españolas claras y todo lo que en inglés las explica
NEW_LINKS = [(re.compile(rf"\b(?:{es})\b", re.I), re.compile(rf"\b(?:{en})\b", re.I)) for es, en in (
    (r"cuando", r"when\w*|as|once|while|after|before|if|until|by the time|time|\w+ing"), (r"mientras", r"while|as|when|whilst|long|during|\w+ing|and"),
    (r"porque|ya que|puesto que", r"because|since|for|as|so|why|due|reason"),
    (r"aunque|a pesar", r"though|although|despite|spite|even|but|while|if|still|yet|however"),
    (r"antes de", r"before|until|prior|earlier|first|by"), (r"despu[ée]s de|tras", r"after|once|when|following|later|behind|then|since|having"),
    (r"entre", r"between|among\w*|amid|through|in|with|from"), (r"igual que", r"like|as|same|just"), (r"bajo", r"under\w*|beneath|below|low|in|by|short"),
    (r"al otro lado", r"other side|across|beyond|through"), (r"delante de|frente a", r"front|before|facing|ahead|at|against|opposite|to"))]
END = re.compile(rf"(?:{SHORT}[.!?…]+[\"”»’')\]]*(?:\s+|$)|[。！？]+[」』）]*)")


def sentences(text):
    """Las frases de un párrafo. «—¿Vienes? —preguntó ella.» es una: lo que sigue en minúscula continúa la anterior."""
    plain, out, at = " ".join(TAGS.sub("", text.split(NOTE)[0]).split()), [], 0
    for m in END.finditer(plain):
        out.append(plain[at:m.end()].strip())
        at = m.end()
    if plain[at:].strip():
        out.append(plain[at:].strip())
    joined = []
    for piece in out:
        letters = re.search(r"[^\W\d_]", piece)
        # la acotación inglesa que empieza por el nombre tampoco es otra frase: «“Run!” Kaito yelled.»
        tag = joined and re.search(r"[!?…][\"”]$", joined[-1]) and re.fullmatch(r"[A-Z][\w'’-]*(?: \w+){1,3}[.,]", piece)
        if joined and (not letters or letters[0].islower() or tag):
            joined[-1] += " " + piece
        elif letters or re.search(r"\d", piece):
            joined.append(piece)
    return joined


BEADS = {(1, 1): 0.0, (1, 0): 4.0, (0, 1): 4.0, (2, 1): 2.0, (1, 2): 2.0, (2, 2): 3.4, (3, 1): 4.2, (1, 3): 4.2}
RATIO = {"ja": 2.3, "zh": 3.2, "ko": 1.9}  # letras en español por cada una del original; del inglés, 1,05
NAME = re.compile(r"(?<![.!?…—«“\"¿¡]\s)(?<!^)(?<![—«“\"¿¡])\b[A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,}")


def _marks(sentence):
    """Lo que una frase conserva al traducirla: sus cifras, sus nombres propios y si pregunta o exclama."""
    return ({*re.findall(r"\d+", sentence), *NAME.findall(sentence)}, bool(re.search("[?？]", sentence)), bool(re.search("[!！]", sentence)))


def _cost(a, b, ratio):
    """Lo mal que casan dos grupos de frases: por su longitud (Gale y Church) y por lo que las dos deberían llevar."""
    long, short = sum(len(s) for s, _ in a) * ratio, sum(len(s) for s, _ in b)
    delta = (short - long) / math.sqrt(max(1.0, (short + long) / 2) * 6.8)
    cost = min(12.0, delta * delta / 2)
    (na, qa, ea), (nb, qb, eb) = ((set().union(*(m[0] for _, m in side)), any(m[1] for _, m in side), any(m[2] for _, m in side))
                                  for side in (a, b))
    cost += 1.6 * (qa != qb) + 0.8 * (ea != eb)
    if na or nb:
        cost += 1.6 * len(na ^ nb) / len(na | nb) - 0.8 * bool(na & nb)
    return cost


def align(there, here, ratio):
    """[(frases del original, frases de la traducción, coste)] emparejadas en orden al menor coste."""
    rows = [(s, _marks(s)) for s in there], [(s, _marks(s)) for s in here]
    if len(there) == len(here) and all(a[1:] == b[1:] and (a[0] == b[0] or a[0] & b[0]) and 0.7 <= len(y) / (len(x) * ratio) <= 1.45
                                       for (x, a), (y, b) in zip(*rows)):
        return [([x], [y], 0.0) for x, y in zip(there, here)]  # lo corriente: frase con frase
    best = {(0, 0): (0.0, None)}
    for i in range(len(there) + 1):
        for j in range(len(here) + 1):
            if (i, j) == (0, 0):
                continue
            options = []
            for (di, dj), price in BEADS.items():
                before = best.get((i - di, j - dj))
                if before is not None and i >= di and j >= dj:
                    cost = _cost(rows[0][i - di:i], rows[1][j - dj:j], ratio) if di and dj else 0.0
                    options.append((before[0] + price + cost, (di, dj), cost))
            if options:
                best[i, j] = min(options)[0], min(options)[1:]
    out, spot = [], (len(there), len(here))
    while spot != (0, 0):
        (di, dj), cost = best[spot][1]
        i, j = spot
        out.append((there[i - di:i], here[j - dj:j], cost))
        spot = i - di, j - dj
    return out[::-1]


def _cut(text, size=60):
    return text if len(text) <= size else text[:size].rsplit(" ", 1)[0] + "…"


def _same(a, b, share=0.9):
    """¿Dicen lo mismo dos frases? Una puede llevar además el sujeto."""
    short = min(len(a), len(b))
    if short < 22 or short < 0.6 * max(len(a), len(b)):
        return False
    words = [re.findall(r"\w+", s.lower()) for s in (a, b)]
    if len({*words[0]} & {*words[1]}) < 0.6 * min(map(len, words)):
        return False
    blocks = difflib.SequenceMatcher(None, *words, autojunk=False).get_matching_blocks()
    return sum(m.size for m in blocks) >= share * min(map(len, words))


def _length_doubt(source, text, ratio):
    """'falta', 'sobra' o None según la longitud. Con un enlace del original sin rastro («while», «mientras») basta una
    diferencia menor para sospechar."""
    share = len(text) / (len(source) * ratio)
    if len(source) * ratio < 50 or 0.88 <= share <= 1.2:
        return None
    lost = any(en.search(source) and not es.search(text) for en, es in LINKS) if ratio < 1.2 else False
    new = any(es.search(text) and not en.search(source) for es, en in NEW_LINKS) if ratio < 1.2 else False
    return "falta" if share < (0.85 if lost else 0.62) else "sobra" if share > (1.25 if new else 1.7) else None


def _odd_one(many, one, ratio=1.0):
    """De varias frases emparejadas con una, la que sobra: sin ella, las longitudes cuadran mejor. None si se unieron bien."""
    whole = len(one) / (sum(map(len, many)) * ratio)
    if whole > 0.86 or len(many) < 2:
        return None
    rest = [(abs(math.log(len(one) / ((sum(map(len, many)) - len(s)) * ratio))), s) for s in many]
    off, extra = min(rest)
    return extra if off < abs(math.log(whole)) and len(extra) >= 12 else None


def _negated(text, strong, soft):
    text = TAG_QUESTION.sub(" ", text)
    return 2 if strong.search(text) else 1 if soft.search(text) else 0


def _pair_doubts(source, text, src):
    """Las dudas de una frase con la suya."""
    fair = converted(source, text, src)
    out = [f"{group}: dice «{new}» donde el original dice «{old}»" for group, old, new in _swapped(source, text, src) if group != fair]
    lost, new = ([n for n in side if n > 1] for side in numbers(source, text, src))
    if {*lost, *new} <= {100, 1000, 10 ** 6} and re.search(r"\btimes\b|\bveces\b", source + text, re.I):
        lost = []  # «a hundred times», «mil veces»: un decir
    if lost and new and not fair and sum(lost) != sum(new):
        out.append(f"cambia una cantidad: {lost[0]:g} por {new[0]:g}")
    if src != "en":
        return out
    she, he = re.search(r"\b(?:she|her|herself)\b", source, re.I), re.search(r"\b(?:he|him|his|himself)\b", source, re.I)
    ella, el = re.search(r"\bella\b", text, re.I), re.search(r"\bél\b", text, re.I)
    if she and not he and el and not ella or he and not she and ella and not el:
        out.append("cambia «él» y «ella»")
    names = [n for n in NAME.findall("x " + source) if re.search(rf"\b{n}\b", text)]
    first = [n for i, n in enumerate(names) if n not in names[:i]]
    if len(first) == 2 and not re.search(r"\b(?:and|or|with|by|than|as)\b", source):
        told = re.search(rf"\ba {first[0]}\b", text)
        if told and not re.search(rf"\ba {first[1]}\b", text) and text.index(first[1]) < told.start():
            out.append(f"puede cambiar quién hace qué: {first[0]} y {first[1]}")
    return out


def _pair_hints(source, text):
    """Lo que una traducción libre también hace («remained intact», «no se había roto»): solo un indicio."""
    out = []
    there, here = _negated(source, NEGATIVE_EN, SOFT_EN), _negated(text, NEGATIVE_ES, SOFT_ES)
    if {there, here} == {0, 2}:
        out.append("el original niega y la traducción no" if there else "la traducción niega y el original no")
    if (UNSURE_EN.search(source) and not UNSURE_ES.search(text)
            or NEARLY_EN.search(source) and not NEARLY_ES.search(text)):
        out.append("da por seguro lo que el original deja en duda o a medias")
    elif SURE_ES.search(text) and not (UNSURE_EN.search(source) or WONDER_EN.search(source)):
        out.append("pone en duda lo que el original afirma")
    return out


def meaning(source, text, src="en", dst="es"):
    """Por qué el sentido de una traducción merece otro vistazo, en frases cortas; [] si nada llama la atención."""
    return list(_look(source, text, src, dst)[0])


def hints(source, text, src="en", dst="es"):
    """Indicios que una traducción libre también da (negación, duda): se enseñan al mirar el párrafo, pero no lo marcan."""
    return list(_look(source, text, src, dst)[1])


def _language(source, src):
    """El idioma del original: el que se dijo o, con «auto», el que delata su escritura."""
    if src and src != "auto":
        return src
    return next((code for code, letters in SCRIPTS if letters.search(source)), "en" if ENGLISH.search(source) else "")


@functools.lru_cache(maxsize=20000)  # la ventana pregunta por las mismas filas cada vez que se pinta
def _look(source, text, src, dst):
    if dst != "es" or not text.strip():
        return (), ()
    src = _language(source, src)
    there, here = sentences(source), sentences(text)
    if not there or not here:
        return (), ()
    ratio, out, weak = RATIO.get(src, 1.05), [], []
    pairs = align(there, here, ratio) if len(there) <= 60 and len(here) <= 60 else [(there, here, 0.0)]
    for a, b, _ in pairs:
        if not b:
            out.append(f"puede faltar: «{_cut(a[0])}»")
        elif not a:
            out.append(f"puede sobrar: «{_cut(b[0])}»")
    for i, one in enumerate(here):
        if any(_same(one, o) for o in here[:i]) and not any(_same(x, y, 0.8) for k, x in enumerate(there) for y in there[:k]):
            out.append(f"repite: «{_cut(one)}»")
    for a, b, _ in pairs:
        if not (a and b):
            continue
        one, two = " ".join(a), " ".join(b)
        if extra := _odd_one(a, two, ratio):
            out.append(f"puede faltar: «{_cut(extra)}»")
        elif extra := _odd_one(b, one, 1 / ratio):
            out.append(f"puede sobrar: «{_cut(extra)}»")
        elif found := _length_doubt(one, two, ratio):
            out.append(f"{'puede faltar parte' if found == 'falta' else 'puede sobrar algo'}: «{_cut(two)}»")
        if src not in ("en", "ja"):
            continue
        out += [f"{doubt} («{_cut(two)}»)" for doubt in _pair_doubts(one, two, src)]
        if src == "en":
            weak += [f"{hint} («{_cut(two)}»)" for hint in _pair_hints(one, two)]
    return tuple(dict.fromkeys(out)), tuple(dict.fromkeys(weak))
