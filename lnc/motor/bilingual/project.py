"""El proyecto bilingüe: los párrafos de cada lado, sus parejas, el estado de cada una y lo que se cambió."""
import dataclasses
import difflib
import hashlib
import json
import time
import uuid
from pathlib import Path

from lnc.motor import convert, translate
from lnc.util import sidefiles

from .align import align

TAIL = ".lnepub.bilingue.json"
FORMAT = 1
NEW, REVIEWED, APPROVED, LOCKED = "nuevo", "revisado", "aprobado", "bloqueado"
STATES = (NEW, REVIEWED, APPROVED, LOCKED)
PARA = "\n"        # entre los párrafos de un mismo lado de una pareja
BOOK, HAND, FROM_XLIFF = "traducción cargada", "a mano", "XLIFF"
KEPT = 20          # alternativas por pareja


@dataclasses.dataclass
class Segment:
    """Un párrafo de un archivo. block: su bloque en el libro; chapter: el título bajo el que va."""
    text: str
    block: int
    heading: bool = False
    chapter: str = ""


@dataclasses.dataclass
class Pair:
    """a y b: qué párrafos de cada lado van juntos. text: la traducción de ahora, una línea por párrafo; sure: lo bien que casan;
    history: [[texto, origen, cuándo]] de lo que hubo y lo propuesto."""
    id: str
    a: list
    b: list
    text: str
    state: str = NEW
    origin: str = BOOK
    sure: float = 0
    history: list = dataclasses.field(default_factory=list)


def read_side(path):
    """{"path", "sha", "lang", "title", "segments"} de un archivo compatible. Proceso de trabajo."""
    book = convert.analyze(path)
    return side_of(book, path)


def side_of(book, path):
    segments, chapter = [], ""
    for k, prefix, text in translate.units(book, 0, len(book.blocks)):
        heading = book.blocks[k].kind == "heading"
        if heading:
            chapter = convert._plain(book.blocks[k])
        segments.append(Segment(" ".join(text.split()), k, heading, chapter))
    with open(path, "rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    return {"path": str(path), "sha": sha, "lang": book.language or "es", "title": book.title, "segments": segments}


class LockedError(ValueError):
    """La pareja está bloqueada."""


class Project:
    """memory: [[original, traducción, origen]] traído de fuera (TMX), que se queda con el proyecto."""

    def __init__(self, source, target, pairs=None, memory=None):
        self.source, self.target, self.pairs, self.memory = source, target, pairs or [], memory or []

    @classmethod
    def build(cls, source, target, glossary=()):
        project = cls(source, target)
        sides = [[(s.text, s.heading) for s in side["segments"]] for side in (source, target)]
        for a, b, sure in align(*sides, glossary):
            project.pairs.append(Pair(uuid.uuid4().hex[:12], list(a), list(b), project._said(b), sure=sure))
        return project

    # Lo que se lee
    def _said(self, b):
        return PARA.join(self.target["segments"][n].text for n in b)

    def original(self, pair):
        return PARA.join(self.source["segments"][n].text for n in pair.a)

    def loaded(self, pair):
        """La traducción como venía en el archivo."""
        return self._said(pair.b)

    def chapter(self, pair):
        side, ids = (self.source, pair.a) if pair.a else (self.target, pair.b)
        return side["segments"][ids[0]].chapter if ids else ""

    def index(self, pair_id):
        return next((n for n, p in enumerate(self.pairs) if p.id == pair_id), None)

    # Lo que se cambia
    def _free(self, *pairs):
        if any(p.state == LOCKED for p in pairs):
            raise LockedError("Está bloqueada: desbloquéala para cambiarla.")

    def put(self, n, text, origin=HAND):
        """Cambia la traducción; la de antes queda entre sus alternativas."""
        pair = self.pairs[n]
        self._free(pair)
        text = PARA.join(" ".join(line.split()) for line in text.split(PARA)).strip()
        if text != pair.text:
            self.offer(n, pair.text, pair.origin)
            pair.text, pair.origin = text, origin
            pair.state = REVIEWED if origin == HAND else NEW

    def offer(self, n, text, origin):
        """Guarda una alternativa sin cambiar nada."""
        pair = self.pairs[n]
        if text.strip() and [text, origin] not in [h[:2] for h in pair.history]:
            pair.history = [*pair.history, [text, origin, round(time.time())]][-KEPT:]

    def mark(self, n, state):
        self.pairs[n].state = state

    def join(self, n):
        """Une la pareja n con la siguiente."""
        one, two = self.pairs[n], self.pairs[n + 1]
        self._free(one, two)
        text = PARA.join(t for t in (one.text, two.text) if t)
        joined = Pair(one.id, one.a + two.a, one.b + two.b, text, NEW, one.origin, min(one.sure, two.sure) if one.b and two.b else one.sure or two.sure,
                      [*one.history, *two.history][-KEPT:])
        self.pairs[n:n + 2] = [joined]

    def split(self, n, a=1, b=1):
        """Parte la pareja: los a primeros párrafos del original y los b primeros de la traducción se quedan; el resto pasa a otra."""
        pair = self.pairs[n]
        self._free(pair)
        lines = pair.text.split(PARA) if pair.text else []
        if not 0 <= a <= len(pair.a) or not 0 <= b <= max(len(pair.b), len(lines)) or not (a or b) or (a == len(pair.a) and b >= len(lines)):
            raise ValueError("No hay nada que dividir ahí.")
        rest = Pair(uuid.uuid4().hex[:12], pair.a[a:], pair.b[b:], PARA.join(lines[b:]), NEW, pair.origin, pair.sure)
        pair.a, pair.b, pair.text, pair.state = pair.a[:a], pair.b[:b], PARA.join(lines[:b]), NEW
        self.pairs.insert(n + 1, rest)

    def shift(self, n, down=True):
        """Pasa el último párrafo de la traducción de n a la pareja siguiente o, al revés, trae a n el primero de la siguiente."""
        one, two = self.pairs[n], self.pairs[n + 1]
        self._free(one, two)
        first, second = ([p.text.split(PARA) if p.text else [] for p in (one, two)])
        if down and first:
            second.insert(0, first.pop())
            one.b, two.b = one.b[:-1], one.b[-1:] + two.b
        elif not down and second:
            first.append(second.pop(0))
            one.b, two.b = one.b + two.b[:1], two.b[1:]
        else:
            raise ValueError("No hay ningún párrafo que mover.")
        for pair, lines in ((one, first), (two, second)):
            pair.text, pair.state = PARA.join(lines), NEW
        for k in (n + 1, n):  # una pareja vacía no dice nada
            if not self.pairs[k].a and not self.pairs[k].b and not self.pairs[k].text:
                del self.pairs[k]

    def snapshot(self):
        """Las parejas de ahora, para deshacer: cada cambio pone listas nuevas, así que basta con copiar las fichas."""
        return [dataclasses.replace(p) for p in self.pairs]

    def refresh(self, side, new):
        """Pone new, el mismo archivo leído otra vez o el libro ya corregido, en el lado "source" o "target": las parejas siguen a
        sus párrafos, los que ya no están salen y los nuevos entran sin pareja. Devuelve cuántos cambiaron."""
        old, field = getattr(self, side)["segments"], "a" if side == "source" else "b"
        moved, fresh = {}, set(range(len(new["segments"])))
        matcher = difflib.SequenceMatcher(None, [s.text for s in old], [s.text for s in new["segments"]], autojunk=False)
        for kind, i0, i1, j0, j1 in matcher.get_opcodes():
            if kind == "equal" or kind == "replace" and i1 - i0 == j1 - j0:
                moved |= {i0 + n: j0 + n for n in range(i1 - i0)}
        fresh -= set(moved.values())
        changed = len(old) - len(moved) + len(fresh)
        kept, where = [], {}
        for pair in self.pairs:
            ids, mine = getattr(pair, field), [moved[n] for n in getattr(pair, field) if n in moved]
            lines = pair.text.split(PARA)
            if field == "b" and len(lines) == len(ids):  # lo que seguía como estaba en el libro cambia con él
                lines = [new["segments"][moved[n]].text if n in moved and line == old[n].text else line
                         for n, line in zip(ids, lines) if n in moved or line != old[n].text]
                changed += pair.text != PARA.join(lines)
                pair.text = PARA.join(lines)
            setattr(pair, field, mine)
            if pair.a or pair.b or pair.text:
                where |= dict.fromkeys(mine, len(kept))
                kept.append(pair)
        setattr(self, side, new)
        self.pairs = kept
        for n in sorted(fresh, reverse=True):  # tras la pareja del párrafo de antes
            at = next((where[k] + 1 for k in range(n - 1, -1, -1) if k in where), 0)
            text = new["segments"][n].text if field == "b" else ""
            self.pairs.insert(at, Pair(uuid.uuid4().hex[:12], [n] if field == "a" else [], [n] if field == "b" else [], text))
        return changed

    def settle(self, new):
        """Tras llevar los textos al libro: cada pareja apunta a sus párrafos de ahora, también las que no tenían ninguno."""
        lines = [(pair, line) for pair in self.pairs for line in pair.text.split(PARA) if line.strip()]
        if len(lines) != len(new["segments"]):
            self.refresh("target", new)
            return
        for pair in self.pairs:
            pair.b = []
        for n, (pair, _) in enumerate(lines):
            pair.b.append(n)
        for pair in self.pairs:
            pair.text = PARA.join(new["segments"][n].text for n in pair.b)
        self.target = new

    def changes(self):
        """({bloque: texto nuevo}, [(bloque tras el que va o -1, texto)], [por qué no]) de lo que difiere de la traducción cargada."""
        texts, extra, problems, last = {}, [], [], -1
        blocks = self.target["segments"]
        for n, pair in enumerate(self.pairs):
            lines = [line for line in pair.text.split(PARA) if line.strip()]
            if pair.b and len(lines) != len(pair.b):
                problems.append((n, f"tiene {len(lines)} párrafos y en el libro son {len(pair.b)}: usa una línea por párrafo"))
            elif pair.b:
                texts |= {blocks[k].block: line for k, line in zip(pair.b, lines) if line != blocks[k].text}
            else:
                extra += [(last, line) for line in lines]
            if pair.b:
                last = blocks[pair.b[-1]].block
        return texts, extra, problems

    # Archivo
    def to_dict(self):
        def side(s):
            return {**s, "segments": [[x.text, x.block, x.heading, x.chapter] for x in s["segments"]]}
        return {"format": FORMAT, "source": side(self.source), "target": side(self.target), "pairs": [dataclasses.asdict(p) for p in self.pairs],
                "memory": self.memory}

    def save(self, path):
        sidefiles.write_json(Path(path), self.to_dict())

    @classmethod
    def load(cls, path):
        """ValueError si no es un proyecto bilingüe o está dañado."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if data["format"] != FORMAT:
                raise ValueError("El proyecto bilingüe es de una versión más nueva de LightScriptor.")
            sides = []
            for name in ("source", "target"):
                raw = data[name]
                sides.append({k: str(raw[k]) for k in ("path", "sha", "lang", "title")} | {
                    "segments": [Segment(str(t), int(k), bool(h), str(c)) for t, k, h, c in raw["segments"]]})
            pairs, seen = [], [set(), set()]
            for raw in data["pairs"]:
                pair = Pair(str(raw["id"]), [int(v) for v in raw["a"]], [int(v) for v in raw["b"]], str(raw["text"]),
                            raw["state"] if raw["state"] in STATES else NEW, str(raw["origin"]), float(raw["sure"]),
                            [[str(t), str(o), float(at)] for t, o, at in raw["history"]][-KEPT:])
                for ids, side, used in ((pair.a, sides[0], seen[0]), (pair.b, sides[1], seen[1])):
                    if any(not 0 <= v < len(side["segments"]) or v in used for v in ids):
                        raise ValueError
                    used.update(ids)
                pairs.append(pair)
            return cls(*sides, pairs, [[str(v) for v in row] for row in data.get("memory", []) if len(row) == 3])
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(str(e) if "versión" in str(e) else "El proyecto bilingüe está dañado.") from e
