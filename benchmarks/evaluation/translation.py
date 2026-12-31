"""Traducción: qué errores ve la aplicación sin preguntar a nadie, cuántas veces se equivoca con una traducción sana y si el
trabajo por lotes pierde, repite o cruza párrafos. Sin red y sin coste: contesta un servicio de mentira."""
import collections
import json
import random
import time
from pathlib import Path
from unittest.mock import patch

from benchmarks.core import family
from benchmarks.generators import pairs as gen
from benchmarks.generators.pairs import Pairs

CORPUS = json.loads((Path(__file__).parents[1] / "corpus" / "translation.json").read_text("utf-8"))["pairs"]
CATEGORIES = tuple(dict.fromkeys(p["category"] for p in CORPUS))
OMISSIONS = ("falta una frase", "falta una oración", "falta un detalle")
ADDITIONS = ("sobra una frase", "sobra una oración", "frase repetida")
MEANING = ("negación", "certeza", "causa", "sujeto", "cantidad", "unidad", "parentesco", "orden")


def told(rows, glossary=(), src="en", dst="es"):
    """[(avisos que se devuelven a la IA, avisos para la persona)] de unos pares (original, traducción)."""
    from lnc.motor import translate
    from lnc.motor.translate import checks
    faults = checks.faults(rows, dst, glossary)
    meaning = getattr(translate, "meaning", None)  # solo lo tienen los motores posteriores a la línea base
    return [([*checks.damage(*pair), *found], meaning(*pair, src, dst) if meaning else []) for pair, found in zip(rows, faults)]


def weak(source, text, src="en", dst="es"):
    """Los indicios que la ventana enseña con el filtro «Posibles cambios de sentido»: no son avisos y se cuentan aparte."""
    from lnc.motor import translate
    found = getattr(translate, "hints", None)
    return found(source, text, src, dst) if found else []


def healthy(case, rows, what="sano", **options):
    found = case.engine(told, rows, **options)
    for (source, text), (faults, people) in zip(rows, found):
        case.count("falsas alarmas para la IA", bool(faults), 1)
        case.count("falsas alarmas para la persona", bool(people), 1)
        case.count("indicios en una traducción sana", bool(weak(source, text, **options)), 1)
        case.check(f"{what}: sin avisos", not faults and not people, f"{source} ‖ {text}", f"{faults} {people}")


def altered(case, source, good, bad, kind, metric=None, **options):
    """Un par estropeado: tiene que avisar, y de algo que no diga ya del bueno."""
    before, after = case.engine(told, [(source, good), (source, bad)], **options)
    fresh = [w for a, b in zip(before, after) for w in b if w not in a]
    case.count(f"exhaustividad: {metric or kind}", bool(fresh), 1)
    # Aparte y sin tocar la comprobación: lo que se encuentra en la lista con el aviso o con el filtro de indicios
    seen = fresh or set(weak(source, bad, **options)) - set(weak(source, good, **options))
    case.count(f"localizable en la lista: {metric or kind}", bool(seen), 1)
    case.check(f"{kind}: avisa", fresh, f"{source} ‖ {good}", bad, critical=metric in ("omisión", "adición"))


@family("translation", "sano-generado", "control")
def sound_generated(case):
    """Párrafos bien traducidos de 1 a 8 frases, con las libertades normales de una traducción."""
    many = case.cycle("frases", (1, 2, 3, 4, 5, 6, 8))
    p = Pairs(case.rng).paragraph(many)
    source, text = gen.english(p), gen.spanish(p, case.rng)
    case.content(source, text)
    healthy(case, [(source, text)])


@family("translation", "sano-corpus", "control", variants=13)
def sound_corpus(case):
    """Las traducciones buenas del corpus escrito a mano, categoría a categoría."""
    kind = case.cycle("categoría", CATEGORIES)
    rows = [(p["source"], good, p["lang"]) for p in CORPUS if p["category"] == kind for good in p["good"]]
    case.content(rows)
    for lang in ("en", "ja"):
        healthy(case, [(s, t) for s, t, code in rows if code == lang], src=lang)


@family("translation", "minimos-diseno", "difícil", variants=13)
def minimal_design(case):
    """Un solo cambio de sentido por par; partición de diseño."""
    _minimal(case, "diseño")


@family("translation", "minimos-reserva", "extrema", variants=13)
def minimal_held_out(case):
    """Un solo cambio de sentido por par; partición reservada, que no se mira para ajustar reglas."""
    _minimal(case, "reserva")


def _minimal(case, split):
    kind = case.cycle("categoría", [c for c in CATEGORIES if c != "sano"])
    rows = [p for p in CORPUS if p["category"] == kind and p["split"] == split]
    if not rows:
        case.skip("no hay pares de esa categoría en la partición")
    case.content(split, rows)
    for p in rows:
        for bad in p["bad"]:
            altered(case, p["source"], p["good"][0], bad, kind, f"{kind} ({split})", src=p["lang"])


def _seeded(case, kinds, metric, sentences):
    kind = case.cycle("error", kinds)
    many = case.pick("frases", sentences)
    for _ in range(40):
        p = Pairs(case.rng).paragraph(many)
        bad = gen.spoil(p, kind, case.rng)
        if bad is None:
            continue
        seed = case.rng.random()
        source, good, wrong = gen.english(p), gen.spanish(p, random.Random(seed)), gen.spanish(bad, random.Random(seed))
        if not gen.similar(good, wrong):
            break
    else:
        case.skip("ningún párrafo se prestaba a ese error")
    case.content(source, wrong)
    altered(case, source, good, wrong, kind, metric or kind)


@family("translation", "omision", "media")
def omission(case):
    """Falta una frase, una oración o un detalle en un párrafo corto."""
    _seeded(case, OMISSIONS, "omisión", (2, 3))


@family("translation", "omision-larga", "extrema")
def long_omission(case):
    """Falta algo en un párrafo de cinco a ocho frases: la longitud total casi no cambia."""
    _seeded(case, OMISSIONS, "omisión en párrafo largo", (5, 6, 8))


@family("translation", "adicion", "media")
def addition(case):
    """Sobra una frase, una oración o se repite una frase en un párrafo corto."""
    _seeded(case, ADDITIONS, "adición", (2, 3))


@family("translation", "adicion-larga", "extrema")
def long_addition(case):
    """Sobra algo en un párrafo de cinco a ocho frases."""
    _seeded(case, ADDITIONS, "adición en párrafo largo", (5, 6, 8))


@family("translation", "sentido", "extrema")
def meaning(case):
    """Negación, certeza, causa, sujeto, cantidad, unidad, parentesco y orden cambiados en frases bien escritas."""
    _seeded(case, MEANING, None, (1, 2, 4))


@family("translation", "combinados", "extrema")
def combined(case):
    """Dos o tres errores a la vez: uno no tapa a otro."""
    kinds = case.rng.sample(sorted(gen.ERRORS), case.cycle("errores", (2, 3)))
    p = Pairs(case.rng).paragraph(case.pick("frases", (3, 4, 6)))
    bad = p
    for kind in kinds:
        bad = gen.spoil(bad, kind, case.rng) or bad
        case.apply("error", kind)
    seed = case.rng.random()
    source, good, wrong = gen.english(p), gen.spanish(p, random.Random(seed)), gen.spanish(bad, random.Random(seed))
    if gen.similar(good, wrong):
        case.skip("los errores se anularon")
    case.content(source, wrong)
    altered(case, source, good, wrong, "combinados", "varios errores")


@family("translation", "superficie", "fácil")
def surface(case):
    """Los errores de forma de tests/translation_quality.py: marcas, números, idioma que queda, glosario y signos."""
    from tests import translation_quality as old
    what = case.cycle("error", tuple(old.SEEDS))
    found = old.seeded()[what]
    case.content(what)
    results = case.engine(old.told, found)
    case.count(f"exhaustividad: {what}", sum(map(bool, results)), len(found))
    for (source, bad), why in zip(found, results):
        case.check(f"{what}: avisa", why, source, bad)
    if what in old.BLOCKING:
        case.check("no se deja aplicar", not [p for w, p in old.blocked() if w == what], critical=True)


@family("translation", "marcas", "difícil")
def marks(case):
    """Cursivas anidadas, notas e iconos: lo bueno pasa y cada marca rota se frena antes de llegar al libro."""
    from lnc.motor.translate.checks import damage
    p = Pairs(case.rng).paragraph(3)
    source, text = gen.english(p).split(" "), gen.spanish(p, case.rng).split(" ")
    shape = case.cycle("marca", ("<i>{}</i>", "<b><i>{}</i></b>", "{} ⟦1⟧", "{} [Nota: El campanario.]", "<i>{} ⟦1⟧</i>"))
    source[1], text[1] = shape.format(source[1]), shape.format(text[1])
    source, text = " ".join(source), " ".join(text)
    case.content(source, text)
    case.equal("lo bueno se deja aplicar", [], case.engine(damage, source, text))
    broken = {"cierre perdido": text.replace("</i>", "", 1), "cruzadas": text.replace("</i></b>", "</b></i>"),
              "icono cambiado": text.replace("⟦1⟧", "⟦2⟧"), "icono repetido": text.replace("⟦1⟧", "⟦1⟧ ⟦1⟧"),
              "nota sin marca": text.replace("[Nota: ", "("), "etiqueta de más": text.replace("<i>", "<i><i>", 1)}
    for what, bad in broken.items():
        if bad != text:
            case.count("marcas rotas frenadas", bool(case.engine(damage, source, bad)), 1)
            case.check(f"{what}: no se deja aplicar", damage(source, bad), text, bad, critical=True)


@family("translation", "glosario", "difícil")
def glossary(case):
    """Un término del glosario flexionado vale; cambiado o sin traducir, no; dentro de otra palabra no cuenta."""
    from lnc.motor.translate.checks import unused
    terms = [("Guild", "Gremio", "Gremios"), ("silver key", "llave de plata", "llaves de plata"), ("mage", "maga", "magas"),
             ("Holy Sword", "Espada Sagrada", "Espadas Sagradas"), ("beast", "bestia", "bestias"), ("lapis", "lapislázuli", "lapislázulis")]
    a, b, many = terms[case.n % len(terms)]
    case.apply("término", a)
    p = Pairs(case.rng).paragraph(2)
    start, end = gen.english(p), gen.spanish(p, case.rng)
    rows = [("singular", f"{start} It was the {a}.", f"{end} Era {b}.", False),
            ("plural", f"{start} They were {a}s.", f"{end} Eran {many}.", False),
            ("sin traducir", f"{start} It was the {a}.", f"{end} Era {a}.", True),
            ("otra palabra", f"{start} It was the {a}.", f"{end} Era otra cosa.", True),
            ("dentro de otra", f"{start} It was pre{a}ish.", f"{end} Era otra cosa.", False)]
    case.content(rows)
    for what, source, text, wrong in rows:
        found = case.engine(unused, source, text, [[a, b]])
        case.count("glosario: aciertos", bool(found) == wrong, 1)
        case.check(f"{what}: {'avisa' if wrong else 'no avisa'}", bool(found) == wrong, f"{source} ‖ {text}", found)


# --- el trabajo por lotes ---

def _chapters(book):
    from lnc.motor import translate
    out, taken = [], set()
    for n, (title, lines) in enumerate(book):
        found = []
        for text in (title, *(translate._hide_icons(t) for t in lines)):
            found.append((translate.fresh(text, taken), text))
            taken.add(found[-1][0])
        out.append(translate.Chapter(f"c{n}", title, tuple(translate.Unit(k, t) for k, t in found), tuple(found)))
    return out


def _run(case, chapters, fake, clock=None, **changes):
    """(estado, {id: traducción}, errores) del motor con el servicio de mentira."""
    from lnc.motor import translate
    from tests.translation_tools import offline

    class Kept(translate.Sink):
        def __init__(self):
            self.done, self.twice, self.errors = {}, [], []

        def saved(self, lot, texts, problems):
            self.twice += [k for k in texts if k in self.done]
            self.done |= texts

        def failed(self, lot, error):
            self.errors.append(error)

    order = translate.Order(**{"engine": "DeepSeek", "src": "en", "dst": "es", "style": {"honorifics": True},
                               "profile": "economico", "letters": 900, "workers": 2} | changes)
    sink = Kept()
    job = translate.Runner(translate.build(order, chapters), sink, key="clave-falsa", polish=False)
    clock = clock or time
    with offline(fake), patch.object(translate.runner.time, "sleep", getattr(clock, "sleep", time.sleep)):
        state = case.engine(job.run)
    return state, sink


@family("translation", "lotes", "difícil", weight=0.2)
def lots(case):
    """El servicio contesta desordenado, a medias, con números de más, cortado o con otra forma: cada párrafo acaba con su
    traducción y una sola vez, y lo que no llegó queda sin traducir, nunca con la de otro."""
    from tests.translation_tools import FakeTransport, reply
    what = case.cycle("respuesta", ("normal", "desordenada", "falta uno", "número de más", "json cortado", "vacía la primera",
                                    "envuelta en texto", "claves con espacio"))
    chapters = case.pick("capítulos", (1, 2, 3))
    pairs = Pairs(case.rng)
    book = [(f"Chapter {c + 1}", [gen.english(pairs.paragraph(case.rng.choice((1, 2, 3)))) for _ in range(case.rng.randrange(6, 20))])
            for c in range(chapters)]
    case.content(book)
    say = lambda text: f"—Es {text}"

    def script(n, asked, body):
        full = {k: say(t) for k, t in asked.items()}
        if not full or what == "normal":
            return None
        if what == "desordenada":
            return dict(reversed(full.items()))
        if what == "falta uno" and len(full) > 1:
            full.pop(next(iter(full)))
            return full
        if what == "número de más" and n == 0:  # un número que nadie pidió: el lote entero se repite, a propósito
            return full | {"999": "Esto no lo pidió nadie."}
        if what == "json cortado" and n % 2 == 0 and len(full) > 1:
            return reply(json.dumps(full, ensure_ascii=False)[:-25], finish="length")
        if what == "vacía la primera" and n == 0:
            return reply("")
        if what == "envuelta en texto":
            return reply("Claro, aquí tienes:\n```json\n" + json.dumps(full, ensure_ascii=False) + "\n```\n¡Listo!")
        if what == "claves con espacio" and n == 0:
            return {f" {k} ": t for k, t in full.items()}
        return None

    found, fake = _chapters(book), FakeTransport(script, say=say)
    state, sink = _run(case, found, fake)
    wanted = {u.id: u.text for c in found for u in c.units}
    wrong = [k for k, t in sink.done.items() if k not in wanted or wanted[k] not in t]
    case.count("párrafos traducidos", len(sink.done), len(wanted))
    case.count("peticiones", len(fake.calls), len(wanted))
    case.check("ninguno con la de otro", not wrong, "", wrong[:4], critical=True)
    case.check("ninguno dos veces", not sink.twice, "", sink.twice[:4], critical=True)
    case.check("están todos", sink.done.keys() == wanted.keys(), len(wanted), f"{len(sink.done)}, {state}, {sink.errors[:2]}")


@family("translation", "fallos-de-red", "difícil", weight=0.1)
def network(case):
    """429 con espera, 500, 503 y corte de conexión, en la primera petición o salteados: se reintenta sin perder ni repetir. Una
    clave mala no se reintenta."""
    from tests.translation_tools import Clock, FakeTransport, http_error
    code = case.cycle("fallo", ("429", "500", "503", "corte", "401"))
    often = case.cycle("frecuencia", ("primera", "cada tres"))
    pairs = Pairs(case.rng)
    book = [("Chapter 1", [gen.english(pairs.paragraph(2)) for _ in range(12)])]
    case.content(code, often, book)

    def script(n, asked, body):
        if code == "401":
            raise http_error(401)
        if n == 0 if often == "primera" else n % 3 == 0:
            raise ConnectionResetError("corte") if code == "corte" else http_error(int(code), 1 if code == "429" else None)

    clock, found = Clock(), _chapters(book)
    fake = FakeTransport(script, say=lambda t: "—Es " + t)
    from lnc.motor import translate
    with patch.object(translate.limits, "RETRY_WAIT", 0, create=True):
        state, sink = _run(case, found, fake, clock, workers=1)
    total = sum(len(c.units) for c in found)
    if code == "401":
        case.check("una clave mala no insiste", len(fake.calls) <= 2 and not sink.done, "≤ 2 peticiones", len(fake.calls))
        case.check("y lo dice", state != "terminado" or sink.errors, got=state)
        return
    case.count("párrafos traducidos tras un fallo de red", len(sink.done), total)
    case.check("están todos", len(sink.done) == total, total, f"{len(sink.done)}, {state}, {sink.errors[:2]}", critical=False)
    case.check("ninguno dos veces", not sink.twice, critical=True)


@family("translation", "respuesta-tardia", "difícil", weight=0.1)
def late(case):
    """Mientras la IA contesta, el usuario corrige a mano, cambia el original o borra un párrafo. Lo suyo manda."""
    from lnc.motor import translate
    from lnc.sesion import translation
    from lnc.sesion.translation import service
    from lnc.util import sidefiles
    from tests.translation_tools import FakeTransport, offline
    what = case.cycle("cambio", ("traducción a mano", "original corregido", "párrafo quitado"))
    pairs = Pairs(case.rng)
    lines = [gen.english(pairs.paragraph(2)) for _ in range(case.pick("párrafos", (4, 8, 14)))]
    case.content(what, lines)
    spot = case.rng.randrange(len(lines))
    fake = FakeTransport(say=lambda t: "—Es " + t)
    arrived, go = fake.hold(lines[spot])
    with patch.object(sidefiles, "SETTINGS", case.dir / "ajustes.json"), offline(fake):
        found = translation.open_book(case.dir / "Libro.pdf")
        try:
            ids = [p.id for p in found.place([("Uno", lines)])]
            order = translate.Order(engine="DeepSeek", src="en", dst="es", style={"honorifics": True}, workers=1)
            job = translation.Job(found, order, ids, "clave-falsa").start()
            case.check("la petición salió", arrived.wait(20))
            mine, changed = "Lo escribí yo.", "A brand new line about the harbor."
            if what == "traducción a mano":
                found.put({ids[spot]: {"text": mine, "hand": True, "src": "en", "dst": "es"}})
            else:
                new = list(lines)
                new[spot:spot + 1] = [changed] if what == "original corregido" else []
                found.place([("Uno", new)])
            go.set()
            job.wait(20)
            now = {p.id: p.text for p in found.places}
            for k, entry in found.entries.items():
                if k in now and not entry["hand"]:
                    case.check("cada traducción es de su original", now[k] in entry["text"], now[k], entry["text"], critical=True)
            if what == "traducción a mano":
                case.equal("lo escrito a mano sigue", mine, found.entries[ids[spot]]["text"], critical=True)
        finally:
            fake.release()
            service.close_all()


@family("translation", "serie-sin-destripes", "difícil", weight=0.3)
def spoilers(case):
    """Del tomo N entran glosario, personajes y datos de los anteriores; nunca de los posteriores ni lo marcado como privado."""
    from lnc.motor import series, translate
    volumes = case.pick("tomos", (3, 5, 9))
    now = case.rng.randrange(1, volumes + 1)
    missing = case.cycle("tomo sin número", (False, True))
    refs = tuple(series.VolumeRef(str(case.dir / f"{i}.txt"), volume=str(i)) for i in range(1, volumes + 1))
    data = {series.path_key(r.path): series.digest({
        "volume": r.volume, "lang": "es", "tr_glossary": [[f"Term{r.volume}x", f"Término{r.volume}x"]],
        "tr_notes": f"Luna{r.volume}x: nota {r.volume}x",
        "timeline": [{"kind": "Lugar", "subject": "Luna", "fact": f"Dato {r.volume}x", "share": True},
                     {"kind": "Secreto", "subject": "Luna", "fact": "Privado"}]}) for r in refs}
    text = "Luna " + " ".join(f"Term{i}x Luna{i}x" for i in range(1, volumes + 1))
    case.content(volumes, now, missing)
    record = series.SeriesRecord("serie", "Serie", volumes=refs, digests=data)
    found = case.engine(translate.from_series, record, refs[now - 1].path, "" if missing else str(now), text, "es")
    sent = found.notes("") + str(found.glossary([]))
    for i in range(1, volumes + 1):
        if i > now and not missing:
            case.check("nada de tomos posteriores", f"{i}x" not in sent, "", sent, critical=True)
        elif i < now and not missing:
            case.check("lo anterior llega", f"Término{i}x" in sent, f"Término{i}x", sent)
    case.check("sin número no llega ningún dato de la historia", not missing or "Dato" not in sent, "", sent, critical=True)
    case.check("lo privado no sale", "Privado" not in sent, "", sent, critical=True)


@family("translation", "coherencia", "media", weight=0.3)
def consistency(case):
    """Un nombre traducido de dos formas en el libro se señala; siempre igual, no."""
    from lnc.motor import translate
    good = case.cycle("sano", (True, False))
    names = [("Ironwood", "Bosquehierro", "Palohierro"), ("Stormhold", "Fortaleza Tormenta", "Bastión del Trueno")]
    a, b, other = case.rng.choice(names)
    p = Pairs(case.rng)
    rows = []
    for n in range(case.pick("apariciones", (10, 16, 24))):
        s = p.paragraph(1)
        rows.append((n, f"{gen.english(s)[:-1]} near {a}.", f"{gen.spanish(s, case.rng)[:-1]} cerca de {b if good or n % 2 else other}."))
    case.content(rows)
    found = [t for t, _ in case.engine(translate.inconsistent, rows, [[a, b]])]
    case.count("coherencia: aciertos", (a in found) != good, 1)
    case.check("lo coherente no avisa" if good else "avisa de las dos formas", (a in found) != good, a, found)


@family("translation", "idiomas", "media", lang="varios")
def languages(case):
    """Coreano, chino y japonés: letras del original que quedan, texto cortado y traducción sana."""
    rows = {"ja": ("時計台の鐘が鳴ると、町の人々はみな足を止めて空を見上げた。雪が降り始めていた。",
                   "Cuando sonó la campana de la torre, todos se detuvieron y miraron al cielo. Empezaba a nevar."),
            "zh": ("钟楼的钟声响起时，镇上的人们都停下脚步，抬头望着天空。雪开始下了。",
                   "Cuando sonó la campana de la torre, la gente del pueblo se detuvo y miró al cielo. Empezó a nevar."),
            "ko": ("시계탑의 종이 울리자 마을 사람들은 모두 걸음을 멈추고 하늘을 올려다보았다. 눈이 내리기 시작했다.",
                   "Cuando sonó la campana de la torre, todos los del pueblo se detuvieron y miraron al cielo. Empezó a nevar.")}
    lang = case.cycle("idioma", tuple(rows))
    source, good = rows[lang]
    what = case.cycle("texto", ("sano", "letra suelta", "cortado", "sin traducir"))
    text = {"sano": good, "letra suelta": good.replace("cielo", source[-4:-2]), "cortado": good[:22], "sin traducir": source}[what]
    case.content(lang, what)
    if what == "sano":
        healthy(case, [(source, text)], src=lang)
    else:
        altered(case, source, good, text, what, f"{what} ({lang})", src=lang)
