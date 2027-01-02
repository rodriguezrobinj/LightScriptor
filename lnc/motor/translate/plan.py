"""El plan de un trabajo: qué lotes salen, en qué orden y cuánto ocupan. El que se enseña antes de empezar es el mismo que se
ejecuta, y sus tokens se cuentan sobre los mensajes de verdad."""
import dataclasses
import functools

from .budget import cost
from .capabilities import PRICES_DATE, capabilities, character_price
from .context import PROFILES, chapter_parts, digest, lot_context
from .engines import AI, CHAPTER, ENGINES
from .extras import count_tokens
from .prompts import review_messages, translate_messages
from .segments import LIMITS, batches, cut_up, weight
from .tasks import summary_messages
from lnc.motor.series import narrative

SPAN = 6  # lotes de cada tramo de un capítulo enorme, en los perfiles que lo permiten
REPLY = 1.25  # tokens de la respuesta por cada uno del original: medida con novelas al español
SUMMARY_REPLY = 300  # tokens de un resumen

_count = functools.lru_cache(512)(count_tokens)  # la instrucción y el capítulo se repiten en todos los lotes


@dataclasses.dataclass(frozen=True)
class Unit:
    """Un párrafo que se pide. id: su aparición en el libro; twins: otras que reciben la misma traducción; old: la que ya
    tiene, al revisar."""
    id: str
    text: str
    twins: tuple = ()
    old: str = ""


@dataclasses.dataclass(frozen=True)
class Chapter:
    """lines: [(id, original)] de todo el capítulo, para el contexto; units: lo que se pide; before: [(original,
    traducción)] justo antes; known: {id: traducción ya hecha}, para el contexto de los que siguen."""
    id: str
    title: str
    units: tuple
    lines: tuple = ()
    before: tuple = ()
    known: dict = dataclasses.field(default_factory=dict, hash=False)
    previous: str = ""

    @functools.cached_property
    def texts(self):
        """Los originales de lines: cada lote los mira, y un capítulo enorme tiene miles de lotes."""
        return [text for _, text in self.lines]


@dataclasses.dataclass(frozen=True)
class Order:
    """Lo que se pidió, sin secretos: se guarda con el trabajo y no cambia aunque cambien las preferencias. mode:
    "translate" o "review". reviewer: el modelo que revisa, si es otro del mismo motor. letters y window: lo que el usuario
    puso a mano."""
    engine: str
    src: str
    dst: str
    mode: str = "translate"
    model: str = ""
    base: str = ""
    profile: str = "completo"
    glossary: tuple = ()
    style: dict = dataclasses.field(default_factory=dict, hash=False)
    workers: int = 3
    letters: int | None = None
    window: int | None = None
    reviewer: str = ""

    def saved(self):
        """Como se guarda: solo tipos de JSON."""
        return dataclasses.asdict(self)

    @classmethod
    def load(cls, data):
        fields = {f.name for f in dataclasses.fields(cls)}
        data = {k: v for k, v in dict(data).items() if k in fields}
        data["glossary"] = tuple(tuple(pair) for pair in data.get("glossary") or ())
        return cls(**data)

    @property
    def kind(self):
        return ENGINES[self.engine]["kind"]

    @property
    def ai(self):
        return self.kind in AI

    @property
    def rules(self):
        return PROFILES[self.profile]

    @property
    def capabilities(self):
        return capabilities(ENGINES[self.engine], self.model or ENGINES[self.engine].get("model", ""), self.window, self.base)

    @property
    def thinks(self):
        """¿El modelo va a razonar antes de contestar? Lo cobra, y cuánto no se sabe hasta que contesta."""
        return "calm" in ENGINES[self.engine] and self.rules.thinks

    @property
    def reviewing(self):
        """El mismo pedido, dicho para quien revisa: con su modelo, si es otro."""
        return dataclasses.replace(self, model=self.reviewer, reviewer="") if self.reviewer else self

    @property
    def price(self):
        return self.capabilities.price if self.ai else character_price(self.kind)


@dataclasses.dataclass
class Lot:
    """Un lote: lo que se guarda de una vez. lane: el tramo del que forma parte; los de un tramo van en orden, cada uno con
    la traducción del anterior delante."""
    id: int
    chapter: Chapter
    lane: int
    units: list
    start: int = 0  # del capítulo: posición de su primer y su último párrafo
    end: int = 0
    requests: int = 1
    input: int = 0
    shared: int = 0  # de input, lo que se repite igual en los demás lotes del capítulo
    output: int = 0
    letters: int | None = None  # por petición
    review: int = 0  # entrada de su revisión, en los perfiles que la hacen


@dataclasses.dataclass
class Plan:
    order: Order
    lanes: list
    problems: dict  # id -> por qué no se puede enviar
    summaries: int = 0
    summary_input: int = 0
    contexts: dict = dataclasses.field(default_factory=dict)

    @property
    def lots(self):
        return [lot for lane in self.lanes for lot in lane]

    def estimate(self):
        """Lo que va a gastar. usd: sin contar la caché del proveedor; low: con ella; high: además, repasando lo dudoso de
        todos los lotes. None si no se sabe el precio: un precio desconocido es un coste desconocido."""
        lots, order, data = self.lots, self.order, self.order.capabilities
        tokens_in = sum(lot.input for lot in lots) + self.summary_input
        tokens_out = sum(lot.output for lot in lots) + self.summaries * SUMMARY_REPLY
        review = order.mode == "translate" and order.ai and order.rules.review
        extra_in = extra_out = 0
        if order.ai and order.mode == "translate":  # la segunda pasada: la instrucción otra vez y una cuarta parte del lote
            extra_in = sum(lot.shared + (lot.input - lot.shared) // 2 for lot in lots)
            extra_out = tokens_out // 4
        # La revisión puede hacerla otro modelo, con otro precio
        check_in, check_out = (sum(lot.review for lot in lots), tokens_out // 10) if review else (0, 0)
        seen, cached = set(), 0
        for lot in lots:
            if lot.chapter.id in seen:
                cached += lot.shared
            seen.add(lot.chapter.id)
        price = order.price
        check = cost(order.reviewing.price, check_in, check_out) if review else 0.0
        plus = lambda usd: None if usd is None or check is None else usd + check  # noqa: E731
        usd = cost(price, tokens_in, tokens_out)
        low = usd - cached * (price[0] - data.cached) / 1_000_000 if price and data.cached is not None else usd
        return {"requests": sum(lot.requests for lot in lots) + len(lots) * review + self.summaries, "input": tokens_in + check_in,
                "output": tokens_out + check_out, "usd": plus(usd), "low": plus(low),
                "high": plus(cost(price, tokens_in + extra_in, tokens_out + extra_out)),
                "repair": extra_in + extra_out, "cached": cached, "paragraphs": sum(len(lot.units) for lot in lots),
                "chapters": len(seen), "lots": len(lots), "unit": "tokens" if order.ai else "letras", "thinks": order.thinks}


def lot_letters(order, system):
    """Letras por lote que caben en el modelo: con su instrucción, un margen y sitio para la respuesta."""
    usual = min(LIMITS[order.kind][1], order.letters or LIMITS[order.kind][1])
    if not order.ai:
        return usual
    data = order.capabilities
    room = data.window * 0.95 - system - 600
    return max(500, min(usual, int(room / (1 + 1.6) * 3.8), int(data.output / 1.6 * 3.8)))


def _tokens(order, messages):
    system, shared, user = messages
    if not order.ai:
        return 0, 0
    return _count(system) + _count(shared) + count_tokens(user), _count(system) + _count(shared)


def measure(order, texts, glossary, context, style, letters=None):
    """(peticiones, entrada, de ella lo repetido, salida) de traducir texts: con los mensajes que saldrían."""
    parts, _, _, groups, _ = cut_up(texts, order.kind, letters)
    if not order.ai:
        letters_out = sum(map(len, parts))
        return len(groups), letters_out, 0, 0
    total = shared = 0
    for group in groups:
        part = [parts[n] for n in group]
        near = [*context, *((parts[n], parts[n]) for n in range(group[0]))][-(style.get("near") or 5):]
        more, same = _tokens(order, translate_messages(part, order.src, order.dst, glossary, near, style))
        total, shared = total + more, shared + same
    return len(groups), total, shared, int(sum(count_tokens(p) + 6 for p in parts) * REPLY)


def lot_inputs(order, lot, summary="", known=None):
    """(glosario, contexto, style) de un lote. known: {id: traducción}; lo que aún no la tiene va solo en original."""
    lines, known = lot.chapter.texts, known if known is not None else lot.chapter.known
    glossary, style = lot_context(order.rules, order.glossary, order.style, lines, lot.start, lot.end, summary)
    if now := narrative.until(order.style.get("dated"), int(lot.chapter.id) if lot.chapter.id.isdigit() else 0, "\n".join(lines[lot.start:lot.end])):
        style["notes"] = "\n".join(filter(None, [style.get("notes"), *now]))
    if not order.ai or order.capabilities.window < 16_000:  # un modelo local suele tener poca memoria: el capítulo no cabe
        style["chapter"] = ""
    near = order.rules.near
    before = [(text, known.get(k, "")) for k, text in lot.chapter.lines[max(0, lot.start - near):lot.start]]
    return glossary, [*lot.chapter.before, *before][-near:], style


def uses_summary(order, chapter):
    """La misma decisión para la estimación, la ejecución y los envíos aplazados."""
    if not order.ai or not order.rules.chapter:
        return order.ai and order.rules.summary
    text = "\n".join(chapter.texts)
    return (len(text) > CHAPTER or order.capabilities.window < 16_000
            or _count(text) > order.capabilities.window * 0.65)


def summary_parts(order, chapter):
    """Reserva espacio para la memoria anterior, instrucciones y respuesta incluso en japonés."""
    if order.mode != "translate" or ENGINES[order.engine].get("custom"):
        return ()
    if sum(map(len, chapter.texts)) <= LIMITS[order.kind][1] and not order.rules.chapter:
        return ()
    room = int(order.capabilities.window * 0.7) - 3000
    if room < 1000:
        return ()
    limit = CHAPTER if _count("\n".join(chapter.texts)) <= room else min(CHAPTER, int(room / 1.15))
    return tuple(chapter_parts(chapter.texts, limit))


def consecutive(left, right):
    """No confundir una selección discontinua con capítulos vecinos."""
    return not (left.id.isdigit() and right.id.isdigit()) or int(right.id) == int(left.id) + 1


def extract(order, chapter):
    return digest(chapter.texts, order.style.get("names") or ())


def build(order, chapters, summaries=None):
    """El Plan de order sobre chapters ([Chapter]). summaries: {id de capítulo: resumen ya guardado}."""
    plan, summaries, lane = Plan(order, [], {}), summaries or {}, 0
    for chapter in chapters:
        if not chapter.units:
            continue
        place = {k: n for n, (k, _) in enumerate(chapter.lines)}
        summary = ""
        if uses_summary(order, chapter):
            summary = summaries.get(chapter.id, "")
            if not summary:
                summary = extract(order, chapter)
                previous = chapter.previous
                if plan.lanes and consecutive(prior := plan.lanes[-1][0].chapter, chapter):
                    previous = plan.contexts.get(prior.id) or extract(order, prior)
                for index, part in enumerate(summary_parts(order, chapter)):
                    system, _, user = summary_messages(part, order.src, previous, bool(index))
                    plan.summaries += 1
                    plan.summary_input += _count(system) + count_tokens(user)
                    previous = summary
            plan.contexts[chapter.id] = summary
        lots = _review_lots(order, chapter, summary) if order.mode == "review" else _lots(order, chapter, place, summary,
                                                                                           plan.problems)
        # Tramos de un capítulo enorme, cada uno por su lado: solo con un contexto que no depende del tramo anterior
        many = SPAN if order.rules.windows and order.workers > 1 and len(lots) > SPAN * 1.5 else len(lots)
        for n in range(0, len(lots), max(1, many)):
            group = lots[n:n + many]
            for lot in group:
                lot.lane = lane
            plan.lanes.append(group)
            lane += 1
    for n, lot in enumerate(plan.lots):
        lot.id = n
    return plan


def _lots(order, chapter, place, summary, problems):
    lines = chapter.texts
    glossary, style = lot_context(order.rules, order.glossary, order.style, lines, 0, 0, summary)
    system = _tokens(order, translate_messages([], order.src, order.dst, order.glossary, (), style))[0] if order.ai else 0
    letters = lot_letters(order, system)
    if order.ai and letters < 2000 and style["chapter"]:  # el capítulo se come el sitio de los lotes
        letters = lot_letters(order, _tokens(order, translate_messages([], order.src, order.dst, order.glossary, (),
                                                                       style | {"chapter": ""}))[0])
    lots, group, size, most = [], [], 0, LIMITS[order.kind][0]
    units = []
    for unit in chapter.units:
        bad = cut_up([unit.text], order.kind, letters)[4]
        if bad:
            problems[unit.id] = bad[0]
        else:
            units.append(unit)
    for unit in units:
        more = weight(unit.text, order.kind)
        if group and (len(group) >= most or size + more > letters):
            lots.append(group)
            group, size = [], 0
        group.append(unit)
        size += more
    if group:
        lots.append(group)
    out = []
    # Al estimar, el original hace de traducción de lo que aún no la tiene
    guess = {k: chapter.known.get(k) or text for k, text in chapter.lines}
    for group in lots:
        spots = [place[u.id] for u in group if u.id in place] or [0]
        lot = Lot(0, chapter, 0, group, spots[0], spots[-1] + 1)
        glossary, before, style = lot_inputs(order, lot, summary, guess)
        lot.requests, lot.input, lot.shared, lot.output = measure(order, [u.text for u in group], glossary, before, style, letters)
        lot.letters = letters
        if order.ai and order.rules.review:
            pairs = [(u.text, chapter.known.get(u.id) or u.text) for u in group]
            lot.review = _tokens(order, review_messages(pairs, order.src, order.dst, glossary, style))[0]
        out.append(lot)
    return out


def _review_lots(order, chapter, summary):
    place = {k: n for n, (k, _) in enumerate(chapter.lines)}
    units = list(chapter.units)
    out = []
    for group in batches([u.text + u.old for u in units], order.kind):  # cada párrafo va dos veces
        mine = [units[n] for n in group]
        spots = [place[u.id] for u in mine if u.id in place] or [0]
        lot = Lot(0, chapter, 0, mine, spots[0], spots[-1] + 1)
        glossary, _, style = lot_inputs(order, lot, summary)
        lot.input, lot.shared = _tokens(order, review_messages([(u.text, u.old) for u in mine], order.src, order.dst,
                                                               glossary, style))
        lot.output = 40 * len(mine) // 4
        out.append(lot)
    return out


def summary_line(found):
    """La estimación en una línea, para la ventana."""
    dots = lambda n: f"{n:,}".replace(",", ".")  # noqa: E731
    if found["unit"] == "letras":
        text = f"{dots(found['requests'])} peticiones · {dots(found['input'])} letras"
    else:
        text = (f"{dots(found['requests'])} peticiones · entrada ~{dots(found['input'])} · salida ~{dots(found['output'])} "
                f"tokens" + (" y lo que razone el modelo" if found["thinks"] else ""))
    if found["usd"] is None:
        return text + (" · precio desconocido" if found["unit"] == "tokens" else "")
    if not found["high"]:
        return text + " · sin coste"
    low, high = money(found["low"]), money(found["high"])
    return f"{text} · {high if low == high else f'{low}–{high}'} USD (precios de {PRICES_DATE})"


def money(usd):
    """«0,02», «<0,01»."""
    return "0" if not usd else "<0,01" if usd < 0.01 else f"{usd:.2f}".replace(".", ",")
