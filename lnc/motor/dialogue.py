"""Quién habla en cada párrafo. Sale de lo que el texto dice («—Hola —dijo Rem») y, donde calla, de los turnos de la conversación: cada
línea lleva lo segura que es, y lo que se corrige a mano manda."""
import collections
import dataclasses
import functools
import hashlib
import html
import re
import unicodedata

from lnc.motor.convert.typography import SPEECH_VERBS

from .series.bible import appears

DASH = "—―─–"
VERBS = SPEECH_VERBS | set("said says asked asks replied replies answered answers shouted shouts whispered whispers muttered mutters cried cries "
                           "exclaimed exclaims added adds continued continues called calls".split()) | set(
                               "ordenó ordena llamó llama balbuceó tartamudeó bramó rugió chilló anunció advirtió rogó suplicó repuso inquirió "
                               "interrumpió sentenció aseguró prometió reconoció admitió bromeó protestó gruñó sollozó dije pregunté respondí".split())
OPEN = {"«": "»", "“": "”", '"': '"', "「": "」", "『": "』", "‘": "’"}
MARKS = re.compile(r"</?[a-zA-Z][^<>]*>|⟦\d+⟧")
SAID, TOLD = "diálogo", "narración"
GAP = 3  # párrafos de narración tras los que una conversación ya es otra


@dataclasses.dataclass
class Line:
    """Un párrafo con diálogo. parts: [(SAID o TOLD, texto)] en orden; speaker: el personaje o "" si no se sabe; sure: de 0 a 1."""
    block: int
    parts: list
    speaker: str = ""
    sure: float = 0.0

    @property
    def said(self):
        return " ".join(t for kind, t in self.parts if kind == SAID)


def plain(text):
    return " ".join(html.unescape(MARKS.sub("", text)).split())


def split(text):
    """[(SAID o TOLD, texto)] de un párrafo, o [] si no tiene diálogo. Con raya: «—Hola —dijo Rem—. Adiós.»; con comillas, lo de
    dentro, si el párrafo empieza o acaba por ellas o las acompaña un verbo de habla."""
    text = text.strip()
    if text[:1] and text[0] in DASH or re.match(r"-\s?[^\W\d_¿¡]", text):
        out, said = [], True
        # una raya con espacio delante abre el inciso; la que va pegada a la palabra de antes, lo cierra
        for piece in re.split(rf"\s+[{DASH}](?=\S)|(?<=\S)[{DASH}](?=[\s.,;:!?…]|$)|^[{DASH}-]\s*", text):
            piece = piece.strip()
            if not piece and not out:
                continue
            if piece.strip(" .,;:"):
                out.append((SAID if said else TOLD, piece.lstrip(" .,;:") if not said or out else piece))
            said = not said
        return out
    out, at = [], 0
    for m in re.finditer("|".join(f"{re.escape(a)}[^{re.escape(a + b)}]+{re.escape(b)}" for a, b in OPEN.items()), text):
        if before := text[at:m.start()].strip():
            out.append((TOLD, before))
        out.append((SAID, m[0][1:-1].strip()))
        at = m.end()
    if after := text[at:].strip():
        out.append((TOLD, after))
    if not any(kind == SAID for kind, _ in out):
        return []
    told = " ".join(t for kind, t in out if kind == TOLD)
    if out[0][0] != SAID and out[-1][0] != SAID and not _verb(told):  # «el llamado “Rey”»: una palabra entre comillas no es un diálogo
        return []
    return out


def _verb(text):
    return any(w in VERBS for w in re.findall(r"[^\W\d_]+", text.casefold()))


@functools.lru_cache(8)
def _any(forms):
    """Encuentra cualquiera de las formas de una pasada: mirarlas de una en una en cada párrafo costaba casi todo el tiempo."""
    return re.compile("|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True)) or r"(?!)", re.I)


def _named(text, cast):
    """Los personajes que salen en text, por orden. cast: {personaje: (formas…)}."""
    found, low = {}, unicodedata.normalize("NFKC", text)
    seen = {m.casefold() for m in _any(tuple(f for forms in cast.values() for f in forms)).findall(low)}
    if not seen:
        return []
    for name, forms in cast.items():
        spots = [text.casefold().find(f.casefold()) for f in forms if any(f.casefold() in s or s in f.casefold() for s in seen) and appears(f, text)]
        if spots:
            found[name] = min(spots)
    return sorted(found, key=found.get)


def _from_tag(told, cast):
    """(quién, seguridad) según el inciso: el personaje pegado al verbo de habla; otro que solo salga ahí, con menos."""
    names = _named(told, cast)
    if not names:
        return "", 0.0
    for m in re.finditer(r"[^\W\d_]+", told):
        if m[0].casefold() in VERBS:
            after, before = told[m.end():m.end() + 40], told[max(0, m.start() - 40):m.start()]
            near = _named(re.split(r"[,.;:]| a | to ", after)[0], cast) or _named(re.split(r"[.;:]", before)[-1], cast)
            if near:
                return near[0], .95
    return (names[0], .6) if len(names) == 1 else ("", 0.0)


def attribute(paragraphs, cast, fixed=None):
    """[Line] de los párrafos con diálogo. paragraphs: [(bloque, texto)] en orden; cast: {personaje: (formas…)}; fixed: {bloque:
    personaje} corregido a mano ("" es «nadie de la lista»)."""
    out, turn, quiet, lead = [], [], 0, ""
    for block, text in paragraphs:
        text = plain(text)
        parts = split(text)
        if not parts:
            quiet += 1
            names = _named(text, cast)
            # «Rem se volvió hacia él:» antes de una raya dice quién habla
            lead = names[0] if names and (text.rstrip().endswith(":") or len(names) == 1 and len(text) < 160) else ""
            sure_lead = .85 if text.rstrip().endswith(":") else .5
            if quiet > GAP:
                turn = []
            continue
        line = Line(block, parts)
        told = " ".join(t for kind, t in parts if kind == TOLD)
        line.speaker, line.sure = _from_tag(told, cast)
        if not line.speaker and not _verb(told):
            if lead:
                line.speaker, line.sure = lead, sure_lead
            elif len(turn) >= 2 and turn[-1] != turn[-2]:  # dos que se turnan
                line.speaker, line.sure = turn[-2], .4
        if fixed and block in fixed:
            line.speaker, line.sure = fixed[block], 1.0
        turn = [*turn, line.speaker][-4:] if line.speaker else []
        quiet, lead = 0, ""
        out.append(line)
    return out


def spots(paragraphs):
    """{bloque: seña} de cada párrafo: por su texto y el de antes, para que lo corregido a mano lo encuentre aunque el libro se edite."""
    out, before = {}, ""
    for block, text in paragraphs:
        text = plain(text)
        out[block] = hashlib.sha1(f"{before}\n{text}".encode()).hexdigest()[:16]
        before = text
    return out


# --- Cómo habla cada uno ---

TU, USTED = re.compile(r"\b(?:tú|ti|contigo|eres|estás|tienes|quieres|puedes|sabes|vas|haces|dices|crees|vos)\b", re.I), re.compile(
    r"\b(?:usted|ustedes)\b", re.I)
WORD = re.compile(r"[^\W\d_]{3,}")
ENOUGH = 8  # líneas para decir cómo habla alguien


@dataclasses.dataclass
class Voice:
    """Cómo habla un personaje, contado en sus líneas. own: las palabras que repite él y casi nadie más."""
    lines: int = 0
    words: float = 0
    asks: float = 0
    cries: float = 0
    tu: int = 0
    usted: int = 0
    own: tuple = ()

    @property
    def manner(self):
        return "" if self.tu + self.usted < 3 else "de usted" if self.usted > self.tu * 2 else "de tú" if self.tu > self.usted * 2 else "de tú y de usted"

    def told(self):
        """En una frase, para la ficha y para la IA."""
        size = "frases muy cortas" if self.words < 5 else "frases cortas" if self.words < 10 else "frases largas" if self.words > 22 else ""
        return "; ".join(filter(None, [self.manner and f"trata {self.manner}", size, "exclama mucho" if self.cries > .5 else "",
                                       "pregunta mucho" if self.asks > .5 else "", self.own and "repite " + ", ".join(f"«{w}»" for w in self.own)]))


def voices(lines, least=.6):
    """{personaje: Voice} con las líneas de las que se sabe quién habla."""
    mine = collections.defaultdict(list)
    for line in lines:
        if line.speaker and line.sure >= least:
            mine[line.speaker].append(line.said)
    words = {name: collections.Counter(w for t in said for w in set(WORD.findall(t.casefold()))) for name, said in mine.items()}
    everyone = sum(words.values(), collections.Counter())
    total, out = sum(map(len, mine.values())), {}
    for name, said in mine.items():
        n = len(said)
        # suya: en 3 líneas o más, y al menos el triple de a menudo que en boca de los demás
        own = [w for w, k in words[name].most_common(40) if k >= 3 and k / n > 3 * (everyone[w] - k + .5) / max(1, total - n)] if total > n else []
        out[name] = Voice(n, sum(len(t.split()) for t in said) / n, sum("?" in t for t in said) / n, sum("!" in t for t in said) / n,
                          sum(bool(TU.search(t)) for t in said), sum(bool(USTED.search(t)) for t in said), tuple(own[:4]))
    return out
