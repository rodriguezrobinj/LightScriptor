"""Léxico expandido de Hunspell y reconocimiento morfológico rápido para el informe de calidad."""

import functools
import gzip
import hashlib
from pathlib import Path
import unicodedata

from lnc.motor.convert import language


# Extranjerismos frecuentes en novelas ligeras en español: no son erratas aunque falten en es_ES
LOANWORDS = frozenset(
    "shock stock swing jet pub katana dojo tatami karate judo geisha manga anime otaku ninja samurái samurai "
    "sushi ramen okay ok sake bento futon yukata kimono obi shogun kendo aikido aloe "
    "boss buff debuff mana skill skills level spawn loot npc raid guild party quest "
    "club rock pop jazz blues punk rap show tour fan fans "
    "bar vip spa zen yoga fitness sprint ring "
    "chat email mail web wifi online offline link blog app spam hacker troll "
    "flash zoom click clip stop start play pause test quiz ranking top "
    "jeans shorts smoking loft hall hobby".split()
)

# Prefijos productivos en español sobre una forma ya conocida
PREFIXES = (
    "contra", "super", "archi", "cuasi", "multi", "hiper", "ultra", "tecno", "micro",
    "semi", "anti", "auto", "mega", "nano", "mini", "post",
    "sub", "pre", "pos", "des",
    "ex", "re", "in",
)

_NO_ACCENT = str.maketrans("áéíóúÁÉÍÓÚ", "aeiouAEIOU")
_ACCENT_MARKS = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú"}
_ACCENTED = frozenset("áéíóú")

# Pronombres enclíticos simples y combinaciones válidas de dos en español
_CLITICS_1 = ("les", "los", "las", "nos", "me", "te", "se", "le", "lo", "la", "os")
_CLITICS_2 = (
    tuple(a + b for a in ("me", "te", "nos", "os") for b in ("lo", "la", "los", "las"))
    + tuple("se" + b for b in ("me", "te", "le", "les", "lo", "la", "los", "las", "nos", "os"))
)

_DIM_ECITO = ("ecitos", "ecitas", "ecito", "ecita", "ecillos", "ecillas", "ecillo", "ecilla")
_DIM_CITO = ("citos", "citas", "cito", "cita", "cillos", "cillas", "cillo", "cilla")
_DIM_SIMPLE = ("itos", "itas", "ito", "ita", "illos", "illas", "illo", "illa", "ajos", "ajas", "ajo", "aja")
_SUPERLATIVES = ("ísimos", "ísimas", "ísimo", "ísima")
# Formas dobles admitidas por la RAE (-iaco / -íaco) en ambos sentidos
_DOUBLE_FORMS = (("iaco", "íaco"), ("iaca", "íaca"), ("iacos", "íacos"), ("iacas", "íacas"))


def _dict_base(base):
    """Ruta base de un diccionario Hunspell, sin extensión .dic/.aff."""
    p = Path(base)
    return p.with_suffix("") if p.suffix.lower() in (".dic", ".aff") else p


def dict_sha1(base):
    """SHA-1 de <base>.dic + <base>.aff para verificar que .words.gz corresponde al diccionario actual."""
    b = _dict_base(base)
    digest = hashlib.sha1()
    digest.update(b.with_suffix(".dic").read_bytes())
    digest.update(b.with_suffix(".aff").read_bytes())
    return digest.hexdigest()


def header_sha1(path):
    """Extrae el hash de la cabecera «#sha1=…» de un archivo .words.gz, o cadena vacía si no la tiene."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        first = f.readline().strip()
    return first[6:] if first.startswith("#sha1=") else ""


def _apply_sfx(word, rule):
    if not rule.cond_regexp.search(word):
        return None
    base = word[:-len(rule.strip)] if rule.strip else word
    return base + rule.add


def _apply_pfx(word, rule):
    if not rule.cond_regexp.search(word):
        return None
    base = word[len(rule.strip):] if rule.strip else word
    return rule.add + base


def expand(base):
    """Expande un diccionario Hunspell (.dic + .aff) mediante spylls en el conjunto completo de formas válidas."""
    from spylls.hunspell import Dictionary  # solo al generar o al usar un diccionario propio

    d = Dictionary.from_files(str(_dict_base(base)))
    forbidden = d.aff.FORBIDDENWORD
    only_compound = d.aff.ONLYINCOMPOUND
    need_affix = d.aff.NEEDAFFIX
    sfx_map = d.aff.SFX
    pfx_map = d.aff.PFX

    forms = set()
    for entry in d.dic.words:
        flags = entry.flags
        if (forbidden and forbidden in flags) or (only_compound and only_compound in flags):
            continue
        stem = entry.stem
        if not (need_affix and need_affix in flags):
            forms.add(stem)
        cross_sfx = []
        for flag in flags:
            if flag in sfx_map:
                for rule in sfx_map[flag]:
                    s1 = _apply_sfx(stem, rule)
                    if s1 is None:
                        continue
                    if not (need_affix and need_affix in rule.flags):
                        forms.add(s1)
                    if rule.crossproduct:
                        cross_sfx.append(s1)
                    # Sufijos dobles: un nivel de banderas de continuación del sufijo
                    for cont in rule.flags:
                        if cont in sfx_map:
                            for rule2 in sfx_map[cont]:
                                s2 = _apply_sfx(s1, rule2)
                                if s2 is not None:
                                    forms.add(s2)
                                    if rule.crossproduct and rule2.crossproduct:
                                        cross_sfx.append(s2)
        for flag in flags:
            if flag in pfx_map:
                for rule in pfx_map[flag]:
                    p1 = _apply_pfx(stem, rule)
                    if p1 is None:
                        continue
                    if not (need_affix and need_affix in rule.flags):
                        forms.add(p1)
                    if rule.crossproduct:
                        for sf in cross_sfx:
                            ps = _apply_pfx(sf, rule)
                            if ps is not None:
                                forms.add(ps)
                    for cont in rule.flags:
                        if cont in sfx_map:
                            for rule2 in sfx_map[cont]:
                                ps = _apply_sfx(p1, rule2)
                                if ps is not None:
                                    forms.add(ps)
    return forms


def build(base, out):
    """Genera el archivo .gz de formas expandidas con cabecera «#sha1=…» en la primera línea."""
    base_path = _dict_base(base)
    sha1 = dict_sha1(base_path)
    forms = sorted(expand(base_path))
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0: archivo determinista al regenerar con el mismo diccionario
    with gzip.GzipFile(out_path, "wb", compresslevel=9, mtime=0) as gz:
        gz.write(f"#sha1={sha1}\n".encode("utf-8"))
        gz.write(("\n".join(forms) + "\n").encode("utf-8"))
    return len(forms)


@functools.lru_cache(maxsize=1)
def _default_words():
    """Carga dict/es_ES.words.gz una vez por proceso como frozenset."""
    path = language.SPELL_DIR / "es_ES.words.gz"
    with gzip.open(path, "rb") as f:
        lines = f.read().decode("utf-8").splitlines()
    return frozenset(lines[1:] if lines and lines[0].startswith("#") else lines)


@functools.lru_cache(maxsize=4)
def _custom_words(base_str, dic_mtime, aff_mtime):
    """Expande un diccionario Hunspell propio una vez por proceso, invalidando si cambia el archivo."""
    return frozenset(expand(base_str))


def words():
    """Conjunto de formas del diccionario activo. Vacío si falta o falla al cargar (no se avisa)."""
    custom = language._CUSTOM_DICT
    if custom:
        try:
            b = _dict_base(custom)
            dic, aff = b.with_suffix(".dic"), b.with_suffix(".aff")
            return _custom_words(str(b), dic.stat().st_mtime_ns, aff.stat().st_mtime_ns)
        except Exception:
            return frozenset()
    try:
        return _default_words()
    except OSError:
        return frozenset()


def _accents(word):
    """Variantes solo de tilde aguda (conservando ñ y ü): la sin tilde y una tilde en cada vocal."""
    bare = word.translate(_NO_ACCENT)
    return [bare] + [bare[:i] + _ACCENT_MARKS[c] + bare[i + 1:] for i, c in enumerate(bare) if c in _ACCENT_MARKS]


def _has_accent(word):
    return any(c in _ACCENTED for c in word)


def _known_mente(word, lex):
    """Adverbios en -mente sobre adjetivo femenino o invariable (nunca masculino en -o)."""
    if word.endswith("mente") and len(word) >= 8:
        stem = word[:-5]
        return not stem.endswith("o") and stem in lex
    return False


def _known_enclitic(word, lex):
    """Verbos con uno o dos pronombres enclíticos (infinitivo, gerundio e imperativo, con ajuste de tilde,
    -mos+nos → -monos y -d+os → -os)."""
    for clitic in _CLITICS_2:
        if word.endswith(clitic) and len(word) > len(clitic) + 1:
            stem = word[:-len(clitic)]
            if not _has_accent(stem):
                continue
            plain = stem.translate(_NO_ACCENT)
            if plain.endswith(("ar", "er", "ir", "ando", "iendo", "yendo", "ad", "ed", "id", "a", "e", "an", "en", "mos")):
                if stem in lex or plain in lex:
                    return True
            if clitic.startswith(("se", "nos")) and plain.endswith("mo") and (plain + "s") in lex:
                return True
            if plain in ("da", "di", "ve", "haz", "pon", "ten", "sal", "ven"):
                return True
    for clitic in _CLITICS_1:
        if word.endswith(clitic) and len(word) > len(clitic) + 1:
            stem = word[:-len(clitic)]
            plain = stem.translate(_NO_ACCENT)
            if clitic == "os" and plain.endswith(("a", "e", "i")) and (plain + "d") in lex:
                return True
            if clitic in ("nos", "se") and _has_accent(stem) and plain.endswith("mo") and (plain + "s") in lex:
                return True
            if plain.endswith(("ar", "er", "ir")):
                if (not _has_accent(stem) or stem in lex) and (stem in lex or plain in lex):
                    return True
            elif _has_accent(stem):
                if plain.endswith(("ando", "iendo", "yendo", "ad", "ed", "id", "a", "e", "an", "en", "mos")):
                    if stem in lex or plain in lex:
                        return True
                elif stem in lex and plain.endswith(("n", "z", "l")):
                    return True
            elif plain.endswith(("ad", "ed", "id")) and stem in lex:
                return True
    return False


def _stem_variants(stem):
    """Raíces candidatas al quitar un sufijo diminutivo o superlativo (incluye qu→c, gu→g y c→z)."""
    cands = [stem, stem + "o", stem + "a", stem + "e"]
    if stem.endswith("qu"):
        cands.extend((stem[:-2] + "co", stem[:-2] + "ca"))
    elif stem.endswith("gu"):
        cands.extend((stem[:-2] + "go", stem[:-2] + "ga"))
    elif stem.endswith("c"):
        cands.append(stem[:-1] + "z")
    return cands


def _any_in_lex(cands, lex, restore_accent=False):
    for c in cands:
        if c in lex:
            return True
    if restore_accent:
        for c in cands:
            if any(v in lex for v in _accents(c)[1:]):
                return True
    return False


def _known_diminutive(word, lex):
    """Diminutivos y despectivos productivos (-ito/-ita/-cito/-ecito/-illo/-ajo y plurales)."""
    for suffix in _DIM_ECITO:
        if word.endswith(suffix) and len(word) >= len(suffix) + 2:
            stem = word[:-len(suffix)]
            if not _has_accent(stem) and _any_in_lex(_stem_variants(stem), lex, restore_accent=True):
                return True
    for suffix in _DIM_CITO:
        if word.endswith(suffix) and len(word) >= len(suffix) + 2:
            stem = word[:-len(suffix)]
            if not _has_accent(stem) and _any_in_lex([stem], lex, restore_accent=True):
                return True
    for suffix in _DIM_SIMPLE:
        if word.endswith(suffix) and len(word) >= len(suffix) + 2:
            stem = word[:-len(suffix)]
            if not _has_accent(stem) and _any_in_lex(_stem_variants(stem), lex, restore_accent=True):
                return True
    return False


def _known_superlative(word, lex):
    """Superlativos en -ísimo/-ísima/-ísimos/-ísimas."""
    for suffix in _SUPERLATIVES:
        if word.endswith(suffix) and len(word) >= len(suffix) + 2:
            stem = word[:-len(suffix)]
            if not _has_accent(stem) and _any_in_lex(_stem_variants(stem), lex, restore_accent=True):
                return True
    return False


def _known_double_form(word, lex):
    """Formas dobles válidas -iaco/-íaco (demoniaco/demoníaco, maniaca/maníaca, afrodisiaco/afrodisíaco…)."""
    for plain, accented in _DOUBLE_FORMS:
        if word.endswith(plain) and (word[:-len(plain)] + accented) in lex:
            return True
        if word.endswith(accented) and (word[:-len(accented)] + plain) in lex:
            return True
    return False


def _morph_only(word, lex, allow_prefix=True):
    """True si word deriva por regla morfológica (-mente, enclítico, diminutivo, superlativo o prefijo)
    de una forma del léxico, sin comprobar variantes de tildes."""
    if (_known_mente(word, lex) or _known_enclitic(word, lex)
            or _known_diminutive(word, lex) or _known_superlative(word, lex)):
        return True
    if allow_prefix:
        for prefix in PREFIXES:
            if word.startswith(prefix) and len(word) >= len(prefix) + 3:
                rest = word[len(prefix):]
                if rest in lex or _morph_only(rest, lex, allow_prefix=False):
                    return True
                # Prefijo terminado en vocal + r inicial duplica la r («multi» + «rol» → «multirrol»)
                if prefix[-1] in "aeiou" and rest.startswith("rr") and len(rest) >= 4:
                    single = rest[1:]
                    if single in lex or _morph_only(single, lex, allow_prefix=False):
                        return True
    return False


def _morph_known(word, lex, allow_prefix=True):
    """Reconoce una forma en minúsculas por lista directa, forma doble o derivación morfológica."""
    if word in lex or _known_double_form(word, lex):
        return True
    # Si ya existe una variante solo de tildes en el diccionario («después» para «despues»), es falta de tilde
    if any(v != word and v in lex for v in _accents(word)):
        return False
    if (_known_mente(word, lex) or _known_enclitic(word, lex)
            or _known_diminutive(word, lex) or _known_superlative(word, lex)):
        return True
    if allow_prefix:
        for prefix in PREFIXES:
            if word.startswith(prefix) and len(word) >= len(prefix) + 3:
                rest = word[len(prefix):]
                if _morph_known(rest, lex, allow_prefix=False):
                    return True
                # Prefijo terminado en vocal + r inicial duplica la r («multi» + «rol» → «multirrol»)
                if prefix[-1] in "aeiou" and rest.startswith("rr") and len(rest) >= 4:
                    if _morph_known(rest[1:], lex, allow_prefix=False):
                        return True
    return False


def known(word, lexicon=None):
    """True si word está en el léxico activo o se reduce por morfología regular a una forma del léxico."""
    lex = words() if lexicon is None else lexicon
    if not lex or not word:
        return False
    w = unicodedata.normalize("NFC", word)
    if w in lex:
        return True
    if w.islower():
        return _morph_known(w, lex)
    if w[:1].isupper() and w[1:].islower():
        return _morph_known(w.lower(), lex)
    return False
