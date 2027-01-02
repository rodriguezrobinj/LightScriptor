"""Un trabajo de traducir o revisar, guardado paso a paso: cada envío se apunta antes de hacerlo y cada resultado se confirma
junto con lo que costó. Cuenta lo que pasa en events, que la ventana lee cuando quiere."""
import dataclasses
import hashlib
import json
import queue
import threading
import traceback

from lnc.motor.series import narrative
from lnc.motor.translate import Budget, Order, Runner, Sink, abort_requests, build, failure, limiter_for, profile_name
from lnc.motor.translate.budget import KINDS
from lnc.motor.translate.context import VERSION
from lnc.motor.translate.engines import ENGINES
from lnc.motor.translate.plan import consecutive, extract, summary_parts, uses_summary
from lnc.util.system import disk_reason

from . import store


def order_from(prefs, name, model, base, src, dst, mode="translate"):
    """El pedido a ese motor con lo elegido en «Plan y presupuesto…», sin lo que es de cada libro."""
    info = ENGINES[name]
    judge = str(prefs.get("review_model") or "") if prefs.get("review_engine") in (None, "", name) else ""
    # Google gratis corta con peticiones seguidas y un modelo local va de una en una
    usual = 1 if info["kind"] == "google" or info.get("custom") else 3
    return Order(
        engine=name, src=src, dst=dst, mode=mode, model=judge or model if mode == "review" else model,
        base=base if info.get("custom") else "", profile=profile_name(prefs),
        style={"variant": prefs.get("variant", ""), "honorifics": prefs.get("honorifics", True)} if mode == "translate" else {},
        workers=int(prefs.get("workers") or usual), letters=prefs.get("letters") or None, window=prefs.get("window") or None,
        reviewer=judge if mode == "translate" else "")


def stamp_of(order, chapter):
    """Lo que tiene que seguir igual para que un resumen valga: el texto del capítulo, el modelo, el idioma y cómo se pide."""
    said = [VERSION, order.engine, order.model, order.src, order.base, order.window, chapter.previous, chapter.texts]
    return hashlib.sha1(json.dumps(said, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def plan_for(book, order, wanted):
    """El Plan de traducir o revisar esos párrafos: el mismo que se enseña y que se ejecuta."""
    chapters = book.chapters(wanted, order.dst, order.rules.near, order.rules.repeats or not order.ai, order.mode == "review",
                             include_context=order.ai and (order.rules.summary or order.rules.chapter))
    # Al reanudar, el capítulo anterior puede estar ya traducido por completo.
    chapters = chapters[:max((i + 1 for i, c in enumerate(chapters) if c.units), default=0)]
    summaries = {}
    prior, previous = None, ""
    for index, chapter in enumerate(chapters):
        if uses_summary(order, chapter):
            linked = prior and consecutive(prior, chapter)
            chapter = chapters[index] = dataclasses.replace(chapter, previous=previous if linked else "")
            # Si falta el resumen anterior, aún no se conoce la clave de este.
            found = book.store.summary(chapter.id, stamp_of(order, chapter)) if not linked or previous else ""
            if found and chapter.units:
                summaries[chapter.id] = found
            previous = found or ("" if not chapter.units or summary_parts(order, chapter) else extract(order, chapter))
        elif order.ai and order.rules.chapter:
            previous = extract(order, chapter) if chapter.units else ""
        prior = chapter
    return build(order, chapters, summaries)


def examples(book):
    """Lo corregido a mano, lo último: enseña a la IA el estilo que se quiere."""
    with book.lock:
        found = [(book.text[k], v["text"]) for k, v in book.entries.items() if v["hand"] and k in book.text]
    return [pair for pair in found if 20 <= len(pair[0]) <= 400][-5:]


def dated(book, timeline):
    """Los hechos de este tomo con el capítulo en el que se saben (narrative.dated): ninguno llega a un capítulo anterior."""
    with book.lock:
        sections = [(title, "\n".join(book.text[k] for k in ids)) for title, ids in book.layout]
    return narrative.dated(timeline, sections)


def ids_of(lot):
    return [k for unit in lot.units for k in (unit.id, *unit.twins)]


class _Saver(Sink):
    """Guarda lo que hace el ejecutor en la traducción del libro."""

    def __init__(self, job):
        self.job, self.book, self.answers, self.lock = job, job.book, {}, threading.Lock()

    def _taken(self, lot):
        with self.lock:
            return self.answers.pop(lot.id, [])

    def _try(self, action, *args):
        """action, con su fallo de disco dicho como un fallo de todo el trabajo: no se pide más si no se puede guardar."""
        try:
            return action(*args)
        except OSError as e:
            self.job.events.put(("trouble",))
            raise failure(f"No se pudo guardar la traducción: {disk_reason(e)}.", "disco") from e

    def alive(self, lot):
        book, expected = self.book, self.job.expected
        with book.lock:
            if any(book.version.get(k, 0) == expected.get(k) for k in ids_of(lot)):
                return True
        self._try(book.store.finish, self.job.id, lot.id, store.CANCELLED, "se cambió antes de enviarlo", ())
        self.job.events.put(("done", set(), set(ids_of(lot)), {}))
        return False

    def note(self, lot, what, info):
        if what == "sent":
            self.job.events.put(("sent", lot.id))
            return self._try(self.book.store.sending, self.job.id, lot.id, info)
        with self.lock:
            self.answers.setdefault(lot.id, []).append(info)
        if info["ok"]:
            self.job.events.put(("usage", info["input"], info["output"], info["usd"]))
        return None

    def received(self, lot, texts):
        whole = {k: texts[u.id] for u in lot.units if u.id in texts for k in (u.id, *u.twins)}
        answers = self._taken(lot)
        try:
            self.book.store.received(self.job.id, lot.id, whole, answers)
        except OSError:  # no se puede apuntar: que quede al menos en memoria, y saved dice el fallo y para
            self.answers[lot.id] = answers
            self.saved(lot, texts, {})

    def saved(self, lot, texts, problems):
        self.job.events.put(("done", *self._try(self.book.deliver, self.job, lot, texts, problems, self._taken(lot)), problems))

    def reviewed(self, lot, found):
        self._try(self.book.judge, found, self._taken(lot), (self.job.id, lot.id, store.SAVED, ""))
        self.job.events.put(("reviewed", set(found), sum(result is False for _, result in found.values())))

    def failed(self, lot, error):
        self.job.events.put(("failed", ids_of(lot), str(error)))
        if error.kind != "disco":
            answers = self._taken(lot)
            # Salió y se cortó sin respuesta: quizá se cobró, y repetirlo se pregunta
            lost = any(not info["ok"] and not info["free"] for info in answers)
            self._try(self.book.store.finish, self.job.id, lot.id, store.UNKNOWN if lost else store.FAILED, str(error), answers)

    def say(self, text):
        self.job.events.put(("say", text))

    def summary(self, chapter):
        return self.book.store.summary(chapter.id, stamp_of(self.job.order, chapter))

    def keep_summary(self, chapter, text):
        self._try(self.book.store.keep_summary, chapter.id, stamp_of(self.job.order, chapter), text)


class Job:
    """order: lo que se pidió; wanted: los ids; limits: {"requests", "tokens", "usd"} como mucho; before: lo que ya gastó este
    mismo trabajo antes de reanudarlo; above: el Budget de la serie, y queue el nombre de su cola. state: "activo" hasta el
    suceso ("end", estado). fatal: se paró por algo que también pararía a otro libro."""

    def __init__(self, book, order, wanted, key="", limits=None, before=None, above=None, polish=True, queue_id=""):
        self.book, self.order, self.key, self.polish = book, order, key, polish
        self.events, self.state, self.id, self.plan, self.error = queue.Queue(), "activo", None, None, ""
        self.limits = {k: v for k, v in (limits or {}).items() if v is not None}
        self.before, self.queue, self.fatal = before or {}, queue_id, False
        self.budget = Budget(**self.limits, spent=self.before, above=above)
        self.pausing, self.cancelling = threading.Event(), threading.Event()
        with book.lock:
            self.wanted = list(wanted)
            self.expected = {k: book.version.get(k, 0) for k in self.wanted}  # lo que cambie desde aquí, manda
            book.jobs.append(self)
        self.saver = _Saver(self)
        self.thread = threading.Thread(target=self._run, daemon=True, name="traduccion")

    @property
    def active(self):
        return self.state == "activo"

    def start(self):
        self.thread.start()
        return self

    def _run(self):
        errors = []
        try:
            state = self._work(errors)
        except OSError as e:
            state = "fallido"
            self.events.put(("trouble",))
            errors.append(failure(f"No se pudo guardar la traducción: {disk_reason(e)}.", "disco"))
        except Exception as e:
            state = "fallido"
            errors.append(failure(f"Fallo inesperado al traducir: {e or type(e).__name__}"))
            errors[-1].trace = traceback.format_exc()
        if any(e.kind == "politica" for e in errors):
            state = "bloqueado"
        self.error = "\n".join(dict.fromkeys(str(e) for e in errors))
        self.fatal = any(e.everywhere and (e.kind != "presupuesto" or e.detail) for e in errors)
        try:
            if self.id is not None:
                left = [info for found in self.saver.answers.values() for info in found]  # de lotes que no acabaron
                if left:
                    self.book.store.answered(left)
                self.book.store.end_job(self.id, state, self.error)
        except OSError:
            self.events.put(("trouble",))
        self.book.export()  # en este hilo: con un libro grande tarda, y la ventana no debe esperar
        with self.book.lock:
            self.book.jobs.remove(self)
        for e in errors:
            if getattr(e, "trace", ""):
                self.events.put(("log", e.trace))
        self.state = state
        self.events.put(("end", state, self.error))

    def _work(self, errors):
        self.plan = plan_for(self.book, self.order, self.wanted)
        self.events.put(("plan", self.plan))
        if self.plan.problems:  # lo que no se puede ni enviar: una nota más grande que una petición
            self.events.put(("done", set(), set(), self.plan.problems))
            errors.append(failure(next(iter(self.plan.problems.values())), "contenido"))
        if not self.plan.lots:
            return "fallido" if errors else "terminado"
        self.id = self.book.store.add_job(self.order.saved(), self.limits | {"before": self.before, "queue": self.queue}, [
            (lot.chapter.title, [[k, self.expected.get(k, 0)] for k in ids_of(lot)]) for lot in self.plan.lots])
        local = bool(ENGINES[self.order.engine].get("custom"))
        limiter = limiter_for(self.order.engine, self.order.base, self.order.workers, 1 if local else min(3, self.order.workers))
        runner = Runner(self.plan, self.saver, self.key, self.budget, limiter, self.pausing, self.cancelling, polish=self.polish)
        try:
            state = runner.run()
        finally:
            errors += runner.errors
        return "parcial" if errors and state == "terminado" else state

    def pause(self):
        """No sale nada más; lo que está en camino se espera y se guarda."""
        self.pausing.set()

    def cancel(self):
        """Corta lo que esté en camino. Lo ya guardado se queda."""
        self.pausing.set()
        self.cancelling.set()
        abort_requests(self.cancelling)

    def wait(self, seconds=None):
        self.thread.join(seconds)
        return self.state


def resume(book, job, order, ids, key="", limits=None):
    """El Job que sigue uno que quedó a medias (Translation.unfinished), con lo ya gastado contado. order: el que hay elegido
    ahora, quizá con otro motor."""
    before = dict(job["limits"].get("before") or {})
    spent = {k: before.get(k, 0) + v for k, v in job["spent"].items()}
    limits = limits if limits is not None else {k: job["limits"][k] for k in KINDS if k in job["limits"]}
    # De la cola de una serie: lo que gaste aquí también cuenta en el tope de la serie
    return Job(book, order, ids, key, limits, spent, queue_id=job["limits"].get("queue") or "")
