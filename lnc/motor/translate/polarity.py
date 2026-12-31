"""Indicios de negación y de certeza: qué afirma, niega o deja en duda cada frase. Una traducción libre también los da
(«remained intact», «no se había roto»), así que solo orientan a quien revisa: no marcan el párrafo ni lo vuelven a pedir."""
import re
import unicodedata

NEGATIVE_EN = re.compile(r"\b(?:not|never|no|none|nobody|nothing|nowhere|neither|nor|cannot|without|anything but)\b|n['’]t\b", re.I)
NEGATIVE_ES = re.compile(r"\b(?:no|nunca|jam[áa]s|nadie|nada|ning[úu]n\w*|ni|sin|tampoco)\b", re.I)
NEGATIVE_JA = re.compile("(?:な(?:い|かった|く|けれ|きゃ)|ませ[んぬ]|(?<=[かがさたなばまらわえけせてねべめれきしちにみりび])(?:ん(?=[。、」！!]|$)|ず(?![っつ])|ぬ(?=[。、」])))|まい(?=[。」])|(?<=[うくぐすつぬぶむる])な(?=[。！!」]|$)")

# Palabras que niegan sin decir «no». Lista cerrada: por prefijos sueltos, «under», «inscription» o «después» tapaban una
# negación perdida de verdad.
SOFT_EN = re.compile(
    r"\b(?:un(?!der|cle|it|ion|iv|iq|if|til)\w{3,}|unless|until|"
    r"in(?:ab|ac[ct]|adeq|anim|aud|cap|compa|compe|compl|conc|cons|conv|corr|cred|cur|decis|def(?!in)|diff|edib|eff|escap|ev|exp|fer|fin|flex|"
    r"grat|human|just|san|secur|sens|sign|sol|suff|tact|toler|val|var|vinc|vis|volun|vuln)\w*|"
    r"im(?:mob|mor|mun|pass|pat|perf|pol|poss|prec|prob|pud)\w*|ir(?:reg|rel|res|rev)\w*|il(?:leg|leg|lit|log)\w*|"
    r"dis(?:ab|adv|agr|all|app|arm|b|card|conn|cont|cour|gust|hon|inter|l|m|ob|or|pleas|qual|reg|resp|sat|sol|trust|us)\w*|"
    r"fail\w*|doubt\w*|refus\w+|deny|denie[ds]|denying|hardly|barely|scarcely|seldom|rarely|lack\w*|empty|silen\w+|quiet\w*|avoid\w*|"
    r"stop\w*|quit|instead|rather|miss\w*|ignor\w+|only|few|little|forg[eo]t\w*|else|nothing but|far from|last (?:thing|person|man|woman|place)|"
    r"hard|difficult|free|\w+less|alone|gone|shut|absen\w+|vacant|numb|blind|deaf|mute|bare\w*|naked|penniless|"
    r"(?:is|are|was|were|am|be|been|went|flat|dead) broke|beyond|too \w+ to|awake|sleepless|should(?:n['’]t)? have|ought to|wish\w*|prevent\w*|"
    r"forb[ia]d\w*|reject\w*|stay\w*|remain\w*|cheap|(?:stood|stand|sat|sit|lay|lie|keep|kept|hold|held|be) still|r[au]n (?:out|dry)|out of|short of|yet to|deserted|keep\w*|kept|hold|careful|los(?:e|es|t|ing)|dark\w*)\b", re.I)
SOFT_ES = re.compile(
    r"\b(?:dud\w+|vac[íi]\w+|in(?:c[óo]mod|cap|compa|compe|compl|compr|conc|cons|cre[íi]|curab|decis|def|dif|dign|disp|efic|esper|estab|evit|"
    r"expert|expl|fel|fiel|finit|h[óo]sp|human|just|m[óo]v|mort|mun|negab|qu|sat|segur|sensib|signif|sommn|somn|soport|sufic|[úu]til|vis|"
    r"voluntar|vulner|tact)\w*|im(?:pas|pac|pens|perf|pos|prec|prob|prud|pun)\w*|irr\w+|il(?:eg|[óo]g)\w*|"
    r"des(?:apar|ac|ag|alm|an[ií]m|aprob|arm|at|conf|cono|content|control|cort|cuid|di[cj]|encant|equil|esper|gan|grac|h[aeiu]|hon|ilus|"
    r"inter|leal|memor|nud|obed|ocup|orden|pist|preven|pro[tv]|val|vel|vent)\w*|"
    r"neg[óoa]\w*|nieg\w+|neg[áa]nd\w*|dej[óoa]\w* de|silencio\w*|evit\w+|falt\w+|apenas|ignor\w+|olvid\w+|solo|s[óo]lo|salvo|excepto|menos|"
    r"lejos|rechaz\w+|carec\w+|poc[oa]s?|hasta|en vez|en lugar|call\w+|perd\w+|ausen\w+|imped\w+|impid\w+|fracas\w+|libr\w+ de|"
    r"fuera de|mud[oa]s?|cieg[oa]s?|sord[oa]s?|vela|[úu]ltim\w+|dif[íi]cil\w*|ojal[áa]|tranquil\w+|da igual|"
    r"en paz|rend\w+|rind\w+|lucha\w*|suspend\w+|despiert\w+|quiet[oa]s?|a solas|soledad|desiert\w+|in[úu]til\w*|muert[oa] que|imposibl\w+|cuidado|se (?:acab|agot|termin)\w+|oscur\w+|prefer\w+|prefier\w+|ante su|rar[oa]\w*)\b", re.I)
SOFT_JA = re.compile("[無不未非否欠嫌黙忘失困]|違(?!いない)|だめ|ダメ|駄目|やめ|止め|空っぽ|なし(?=[。、でに])|ばか|しか|だけ|まで|切れ|足り|断[らりるっ]|"
                     "拒|避け|消え|難し|にく[いく]|づら[いく]|すぎ|過ぎ|残念|ひとり|一人|禁|まだ|最後|逃|静|大丈夫|破|めったに")

# Las que niegan tanto como un «no»: si al otro lado no hay rastro de negación, también es un indicio
FIRM_EN = re.compile(r"\b(?:unable|impossible|incapable|refus\w+|denied|fail(?:ed|s|ing)? to)\b", re.I)
FIRM_ES = re.compile(r"\b(?:incapa\w+|imposib\w+|rechaz\w+|se (?:neg|nieg)\w+)\b", re.I)
FIRM_JA = re.compile("不可能|無理|断(?:っ|る|り)|拒")
# Giros que llevan un «no» sin negar la frase: no cuentan
VOID = re.compile(r"\bnot only\b|\bno wonder\b|\bno doubt\b|\bno sooner\b|\bno matter\b|\bwhether or not\b|\bno s[óo]lo\b|\bsin duda\b|"
                  r"\bsin embargo\b|\bno obstante\b|\bno (?:cabe|hay) duda\b|,\s*no\s*\?|¿no\?|\b(?:negó|dijo que no) con la cabeza\b|\bshook (?:her|his|their|my) head\b",
                  re.I)
# Giros que el otro idioma dice a menudo sin negar («couldn't help smiling», «se le escapó una sonrisa»): valen por un quizá
IDIOM_EN = re.compile(
    r",\s*(?:\w+n['’]t \w+|right|huh)\s*\?|\bwhy (?:don['’]t|not)\b|\bno way\b|\bnot at all\b|\bno longer\b|\bno other than\b|\bnone other\b|"
    r"\blong time no see\b|\bnever ?mind\b|\b(?:can['’]t|cannot|couldn['’]t|could not) (?:help|stop|but|wait|stand)\b|\bnot (?:un|in|im|dis|bad)\w*|"
    r"\b(?:do|did|does)(?:n['’]t| not) (?:have|need) to\b|\bneedn['’]t\b|\bdon['’]t (?:worry|mention it|care|mind)\b|\bdoesn['’]t matter\b|"
    r"\bnever fail\w*|\b(?:not|never|no|\w+n['’]t)\b[^.;:?!]*\bwithout\b|\bnot until\b|\bn['’]t (?:\w+ ){1,5}until\b|^\W*no\b(?=[,.!…—-])|"
    r"(?:^|(?<=[.“\"—] ))\W*\w+n['’]t (?:i|you|he|she|it|we|they|this|that)\b|\bnothing (?:could|can) be\b|\bcould(?:n['’]t| not) \w+ more\b", re.I)
IDIOM_ES = re.compile(
    r",\s*(?:verdad|eh)\s*\?|¿verdad\?|¿a que no|\bpor qu[ée] no\b|\bni hablar\b|\ben absoluto\b|\bde nada\b|\bya no\b|\bnada mal\b|\bni idea\b|"
    r"(?:\bno (?:pud|pod|pued)\w+|\bsin poder) (?:evitar\w*|parar|contener\w*|sino|menos que)|\bno m[áa]s\b|\bnada m[áa]s\b|\bno era in\w+|"
    r"\bno (?:hac\w+|hizo) falta\b|\bno (?:ten\w+|tien\w+|tuv\w+) (?:que|por qu[ée])\b|\bno (?:te|se|os) preocup\w+|\bni nada\b|^\W*no\b(?=[,.!…—-])|"
    r"\bno (?:me|te|le|nos|les) import\w+|\bnunca dej\w+ de\b|\bsin (?:querer|falta|parar|remedio)\b|\bno (?:queda|hay) (?:otra|m[áa]s|nada m[áa]s)\b|"
    r"\bno est[áa]\w* mal\b|\bno veo la hora\b|"
    r"\b(?:no|nunca|jam[áa]s|nadie)\b[^.;:?!]*\bsin (?:que|\w+r)\b", re.I)  # «no te vayas sin comer»: dos niegan y afirman
IDIOM_JA = re.compile(
    "仕方(?:が|の)?な[いく]|し(?:ょ|よ)うがな[いく]|かもしれ(?:ない|ません|なかった)|に(?:は)?(?:違い|ちがい)(?:ない|ありません|なかった)|間違いな[いく]|"
    "(?:なけれ|なく|なき)(?:ば|ては|ゃ|ちゃ)(?:なら|いけ)?(?:ない|ません|なかった|なりません)?|ないと(?:いけない|いけません|ならない|だめ|。|$)|"
    "(?:ません|ない|なかった)(?:か|の(?:か|？|\\?))|じゃな(?:い|かった)(?:か|の|？|\\?)|少な|危な[いくか]|切な[いくか]|汚な|幼な|情けな|儚な|"
    "もったいな|とんでもな|申し訳(?:な|ありませ)|つまらな|くだらな|たまらな|思いがけな|はかな[いく]|さりげな|何気な|なくな|知らない(?:人|男|女|顔|声|場所|街|町)|"
    "見知らぬ|思わず|相変わらず|必ず|まず|わずか|はず|いずれ|ずっと|少しず|[ひ一]とつず|ずつ|間もなく|まもなく|限りな|数えきれな|くだらぬ|しか[^。、]{0,6}(?:ない|なかった|ません)|ないうち|悪くな|なく(?=[、]?むしろ)")

UNSURE_EN = re.compile(r"\b(?:maybe|perhaps|probably|possibly|might(?! as well)|likely|supposedly|apparently|presumably|seemingly|"
                       r"seem\w*|(?:looks|looked) (?:like|as if|as though)|appear(?:s|ed) to|it appear(?:s|ed)|"
                       r"(?<!nothing )could (?:be|have)|may (?:be|have)|not sure|allegedly|reportedly|rumou?r\w*|i (?:think|guess|suppose|reckon))\b", re.I)
UNSURE_JA = re.compile("かもしれ|かも(?=[。、…！？!?」]|$)|たぶん|多分|おそらく|恐らく|もしかし|ひょっと|らしい|(?<=[いるただうくすむぶぬつぐ])そう(?:だ|です|だった|でした)(?=[。、…！？」]|$)|(?<!の)よう(?:だ|です|だった|でした)(?=[。、…！？」]|$)|"
                       "みたい(?:だ|です|だった|でした)?(?=[。、…！？」]|$)|気がす")
GUESS_EN = re.compile(r"\b(?:probably|likely|presumably|i (?:guess|suppose))\b", re.I)
GUESS_JA = re.compile("だろう|はず(?:だ|です)|でしょう|と思[うっい]")  # el futuro español («lloverá», «querrás») ya dice que es una conjetura
NEARLY_EN = re.compile(r"\b(?:almost|nearly|about to|barely|hardly|scarcely)\b", re.I)
NEARLY_JA = re.compile("かろうじて|辛うじて|めったに|滅多に|死にかけ|(?<=[ちれえ])かけ(?:た|て)|危うく|あやうく|ところだった|そうになっ|もう少しで|ほとんど|殆ど")
UNSURE_ES = re.compile(
    r"\b(?:casi|por poco|quiz[áa]s?|tal vez|a lo mejor|acaso|probable\w*|posible\w*|puede[ns]?|podr[íi]\w+|pudier\w+|pudies\w+|igual(?! (?:que|de|a|al)\b)|"
    r"seguramente|seguro que|por lo visto|se ve que|seg[úu]n|dic\w+ que|dir[íi]a\w* que|al menos|capaz|supuest\w+|suponer|supon[gíe]\w*|parec\w+|"
    r"aparente\w*|al parecer|deb\w+ de|creo|cre[íi]a?|me parec\w+|dir[íi]a|se dice|cuent\w+|rumor\w*|pud[oe]\w* (?:haber\w*|ser|estar)|imagin\w+|me temo|no sabr?[íé]\w*|no s[ée]|a saber|(?!maría\b|quería)\w+[aei]ría[ns]?|"
    r"(?:habr|sabr|cabr|querr|\w*(?:ten|ven|pon|sal|val|po)dr)ía[ns]?|amenaz\w+|(?:tien|ten)\w+ (?:pinta|aspecto|cara) de|impresi[óo]n|"
    r"(?:habr|ser|estar|tendr)(?:á|án|ás|é|emos))\b|¿", re.I)
FUTURE_ES = re.compile(r"\b(?:\w+r(?:á|án|ás|é|emos|éis)|(?:tien|ten)\w+ que|deb\w+)\b", re.I)
CERTAIN_ES = re.compile(r"\b(?:sin duda|desde luego|por supuesto|claro que|no cabe duda|con toda seguridad|indudablemente|ciertamente)\b", re.I)
CERTAIN_EN = re.compile(r"\b(?:no doubt|doubtless|undoubtedly|of course|certain\w*|surely|sure|definitely|clearly|indeed|obviously|naturally|absolutely|"
                        r"must)\b", re.I)
CERTAIN_JA = re.compile("違いない|ちがいない|間違いな|もちろん|確か|たしか|当然|きっと|必ず")
MAYBE_ES = re.compile(r"\b(?:quiz[áa]s?|tal vez|a lo mejor|puede que)\b", re.I)
WONDER_EN = re.compile(r"\b(?:may|could|can|would|wonder\w*|if|seem\w*|guess\w*|suppos\w+|think|thought|must|should|chance|whether|as though|bet|"
                       r"sort of|kind of|somehow|some|about|around|or)\b|\?", re.I)
WONDER_JA = re.compile("か(?=[。、な？!！?」]|$)|だろう|でしょう|思|もし|はず|そう|くらい|ぐらい|ほど|[?？]")
TRIED_EN = re.compile(r"\b(?:tried|tries|trying|attempt\w*) to\b", re.I)
TRIED_JA = re.compile("[おこそとのほもよろごぞどぼ]うとし[たて]")
TRIED_ES = re.compile(r"\b(?:intent\w+|trat\w+|prob\w+|prueb\w+|quis\w+|quer\w+|procur\w+|esfuer\w+|esforz\w+|busc\w+|pretend\w+|iba[ns]? a|"
                      r"fue a|para|por|afan\w+|empe[ñn]\w+|luch\w+)\b|\bno\b", re.I)
NEARLY_ES = re.compile(r"\b(?:casi|pr[áa]cticamente|a punto|por poco|poco|falt\w+|cerca|apenas|a nada|rozando|medio|moribund\w+|iba[ns]? a|"
                       r"estuv\w+ (?:a|por)|la mayor[íi]a|al borde|entre la vida|a duras penas|por los pelos|justo|nada|rara\w*|raras|poqu\w+|raro|ni)\b", re.I)

EITHER = "⊘"  # lo que queda de un giro: puede negar o no
# Por dónde se parte una frase en oraciones, para comparar cuántas niegan. «ni» y «nor» abren otra que ya se sabe negada
CLAUSE_EN = re.compile(r"[;:—]|\b(?:because|(?<!anything )(?<!nothing )but|so|although|though|while|and|or|when|if|nor)\b", re.I)
CLAUSE_ES = re.compile(r"[;:—]|\b(?:porque|pero|sino|as[íi] que|por lo que|aunque|mientras|y|e|o|u|cuando|si|ni)\b", re.I)
JOINED = re.compile(r"or|nor|ni|o|u", re.I)


def _bare(word):
    return unicodedata.normalize("NFD", word.lower()).encode("ascii", "ignore").decode()


SIDES = {"en": (NEGATIVE_EN, SOFT_EN, IDIOM_EN, CLAUSE_EN), "es": (NEGATIVE_ES, SOFT_ES, IDIOM_ES, CLAUSE_ES),
         "ja": (NEGATIVE_JA, SOFT_JA, IDIOM_JA, None)}


def _denials(text, lang):
    """(oraciones que niegan seguro, las que podrían negar, oraciones). Las dudosas son las de una palabra como «vacío» y las
    unidas a una negada: en «no comió ni durmió» y «didn't eat or sleep» niegan dos, pero solo una lo dice."""
    strong, soft, idiom, clause = SIDES[lang]
    text = idiom.sub(f" {EITHER} ", VOID.sub(" ", text))
    spots = [m for m in clause.finditer(text)] if clause else []
    starts, ends = [0, *(m.end() for m in spots)], [*(m.start() for m in spots), len(text)]
    links = ["", *(m[0] for m in spots)]
    sure = maybe = pieces = 0
    before = False
    for link, a, b in zip(links, starts, ends):
        piece = text[a:b]
        if len(piece.split()) < 2 and clause and len(spots) and not strong.search(piece):
            maybe += link.lower() in ("ni", "nor")  # «ni frío ni calor»
            continue
        pieces += 1
        joined = JOINED.fullmatch(link)
        if strong.search(piece) and link.lower() not in ("ni", "nor"):
            sure, before = sure + 1, True
        elif before and joined or link.lower() in ("ni", "nor") or soft.search(piece) or EITHER in piece:
            maybe += 1
        else:
            before = False
    return sure, sure + maybe, pieces


def _doubt(source, text, src):
    """'segura' si la traducción da por hecho lo que el original deja en duda, 'dudosa' si hace lo contrario, o None."""
    unsure, nearly, tried, certain, wonder = ((UNSURE_JA, NEARLY_JA, TRIED_JA, CERTAIN_JA, WONDER_JA) if src == "ja" else
                                              (UNSURE_EN, NEARLY_EN, TRIED_EN, CERTAIN_EN, WONDER_EN))
    guess = (GUESS_JA if src == "ja" else GUESS_EN).search(source)
    told = UNSURE_ES.search(CERTAIN_ES.sub(" ", text))
    if unsure.search(source) or guess:
        if not told and not (guess and FUTURE_ES.search(text)):
            return "segura"
        if CERTAIN_ES.search(text) and not certain.search(source):
            return "segura"
    elif MAYBE_ES.search(text) and not wonder.search(source):
        return "dudosa"
    if nearly.search(source) and not NEARLY_ES.search(text) or tried.search(source) and not TRIED_ES.search(text):
        return "segura"
    return None


# Lo mismo dicho en los dos idiomas: no explica una negación que solo está en uno («was silent», «no estaba en silencio»)
TWINS = [(re.compile(rf"\b(?:{en})\b", re.I), re.compile(rf"\b(?:{es})\b", re.I)) for en, es in (
    (r"quiet\w*|silen\w+", r"silenc\w+|call\w+"), (r"stay\w*|remain\w*|keep\w*|kept", r"qued\w+|permanec\w+|segu\w+|sigu\w+"),
    (r"alone|only", r"sol[oa]s?|s[óo]lo|a solas"), (r"empty", r"vac[íi]\w+"), (r"los(?:e|es|t|ing)|miss\w*", r"perd\w+|pierd\w+"),
    (r"forg[eo]t\w*", r"olvid\w+"), (r"few|little", r"poc[oa]s?"), (r"dark\w*", r"oscur\w+"), (r"doubt\w*", r"dud\w+"),
    (r"should(?:n['’]t)? have|ought to", r"(?:deber[íi]a\w*|tendr[íi]a\w* que) haber\w*"), (r"refus\w+|den(?:y|ied)", r"neg\w+|nieg\w+"))]


def _apart(source, text):
    """Los dos textos sin sus palabras de sentido negativo comunes: las de la misma raíz («intact», «intacto») y las parejas."""
    for en, es in TWINS:
        if en.search(source) and es.search(text):
            source, text = en.sub("·", source), es.sub("·", text)
    roots = [{_bare(m[0])[:4] for m in soft.finditer(side)} for soft, side in ((SOFT_EN, source), (SOFT_ES, text))]
    same = roots[0] & roots[1]
    return [soft.sub(lambda m: "·" if _bare(m[0])[:4] in same else m[0], side) for soft, side in ((SOFT_EN, source), (SOFT_ES, text))]


def pair_hints(source, text, src):
    """Los indicios de una frase con la suya."""
    out = []
    plain, ours = _apart(source, text) if src == "en" else (source, text)
    there, here = _denials(plain, src), _denials(ours, "es")
    # Con negaciones en los dos lados solo se cuentan si las frases van a la par: una libre reparte las oraciones de otra manera
    even = there[2] == here[2] and src == "en"
    if there[0] > here[1] and (even or not here[1]):
        out.append("el original niega y la traducción no" if not here[1] else "el original niega más veces que la traducción")
    elif here[0] > there[1] and (even or not there[1]):
        out.append("la traducción niega y el original no" if not there[1] else "la traducción niega más veces que el original")
    elif not _denials(text, "es")[1] and (FIRM_JA if src == "ja" else FIRM_EN).search(SIDES[src][2].sub(" ", source)):
        out.append("el original niega y la traducción no")
    elif not _denials(source, src)[1] and FIRM_ES.search(text):
        out.append("la traducción niega y el original no")
    match _doubt(source, text, src):
        case "segura":
            out.append("da por seguro lo que el original deja en duda o a medias")
        case "dudosa":
            out.append("pone en duda lo que el original afirma")
    return out
