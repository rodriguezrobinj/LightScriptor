"""Ejecuta un Plan: varios capítulos a la vez, cada uno con sus lotes en orden. No sabe dónde se guarda nada ni quién mira:
se lo cuenta todo a un Sink."""
import collections
import dataclasses
import threading
import time
import traceback

from .budget import Budget, Gate
from .extras import count_tokens, set_cancel_event, set_gate, set_usage_sink
from .plan import consecutive, extract, lot_inputs, summary_parts
from .tasks import attempt, review, summarize
from .transport import RETRIES, TranslateCancelled, TranslateError, failure

SAME = 3  # capítulos seguidos con el mismo fallo: ya no es cosa de un capítulo
THINKING = 16_000  # tokens de respuesta que se apartan, con un tope, para lo que el modelo razone
GRACE = 3  # segundos que se espera, al cancelar, a una petición que no se puede cortar


class Sink:
    """Lo que el ejecutor necesita de quien guarda. Se llama desde varios hilos a la vez. Este no guarda nada."""

    def note(self, lot, what, info):
        """Cada envío, antes ("sent": devuelve su referencia) y después ("answered"). Si "sent" falla, no se envía."""

    def received(self, lot, texts):
        """Las traducciones recién llegadas ({id: texto}), antes de repasar las dudosas y de saved: ya no se pierden."""

    def saved(self, lot, texts, problems):
        """El lote, terminado. problems: {id: por qué no hay traducción}. Aquí es donde queda guardado."""

    def reviewed(self, lot, found):
        """{id: (traducción que miró, resultado de review)}."""

    def failed(self, lot, error):
        """El lote no se pudo hacer: error es un TranslateError."""

    def say(self, text):
        """Algo que la persona debe saber sin ser un error."""

    def usage(self, tokens_in, tokens_out):
        pass

    def summary(self, chapter):
        """El resumen guardado de ese capítulo, si sigue valiendo."""
        return ""

    def keep_summary(self, chapter, text):
        pass

    def alive(self, lot):
        """¿Sigue haciendo falta? Falso si alguien lo tradujo o lo descartó mientras esperaba."""
        return True


class Either:
    """Un aviso de parada que se cumple con cualquiera de varios."""

    def __init__(self, *events):
        self.events = events

    def is_set(self):
        return any(e.is_set() for e in self.events)


class Runner:
    """pause: no sale nada más y lo que ya salió se espera y se guarda. cancel: además se corta lo que esté en camino."""

    def __init__(self, plan, sink, key="", budget=None, limiter=None, pause=None, cancel=None, retries=RETRIES, polish=True):
        self.plan, self.order, self.sink, self.key = plan, plan.order, sink, key
        self.budget, self.limiter, self.retries, self.polish = budget or Budget(), limiter, retries, polish
        self.pause, self.cancel = pause or threading.Event(), cancel or threading.Event()
        self.halt = threading.Event()  # un fallo que es de todos: lo enciende el hilo que lo ve, antes de soltar su turno
        self.stop = Either(self.pause, self.cancel, self.halt)
        self.errors, self.same, self.closed = [], collections.Counter(), False
        self.lock, self.waiting = threading.Lock(), collections.deque(plan.lanes)
        self.summary_locks = collections.defaultdict(threading.Lock)
        self.prior, self.ready, self.memory = {}, {}, {}
        last = None
        for lane in plan.lanes:
            chapter = lane[0].chapter
            if chapter.id in self.ready:
                continue
            if chapter.id in plan.contexts and last and consecutive(last, chapter):
                self.prior[chapter.id] = last
            self.ready[chapter.id] = threading.Event()
            if chapter.id not in plan.contexts:
                self.ready[chapter.id].set()
            last = chapter
        self.known = {}  # id -> traducción, para el contexto de los lotes que siguen

    def run(self):
        """Hasta que no quede nada que hacer. Devuelve "terminado", "parcial" (algún capítulo falló), "fallido", "pausado"
        o "cancelado"."""
        threads = [threading.Thread(target=self._worker, daemon=True, name=f"traducir-{n}")
                   for n in range(max(1, min(self.order.workers, len(self.plan.lanes))))]
        for thread in threads:
            thread.start()
        since = None
        while any(t.is_alive() for t in threads):
            for thread in threads:
                thread.join(0.05)
            if self.cancel.is_set():
                since = since or time.monotonic()
                if time.monotonic() - since > GRACE:  # espera las cabeceras: no se puede cortar, y nadie la va a esperar
                    break
        self.closed = True
        if self.cancel.is_set():
            return "cancelado"
        if self.halt.is_set():
            return "fallido"
        if self.pause.is_set() and self.waiting:
            return "pausado"
        return "parcial" if self.errors else "pausado" if self.pause.is_set() else "terminado"

    def _worker(self):
        while True:
            with self.lock:
                if self.stop.is_set() or not self.waiting:
                    return
                lane = self.waiting.popleft()
            try:
                try:
                    self._lane(lane)
                finally:
                    # También si ya no queda trabajo o falla el capítulo anterior.
                    self.ready[lane[0].chapter.id].set()
            except TranslateCancelled:
                with self.lock:
                    self.waiting.appendleft(lane)
                return
            except TranslateError as error:
                self._failed(error)
            except Exception as error:  # un fallo nuestro: no se insiste con el resto del libro
                broken = failure(f"Fallo inesperado al traducir: {error or type(error).__name__}")
                broken.trace = traceback.format_exc()
                self.halt.set()
                with self.lock:
                    self.errors.append(broken)

    def _failed(self, error):
        with self.lock:
            self.same[str(error)] += 1
            if error.everywhere or self.same[str(error)] >= SAME:
                self.halt.set()
            if str(error) not in map(str, self.errors):
                self.errors.append(error)

    def _gate(self, lot, order):
        count = count_tokens if order.ai else len
        room = THINKING if order.thinks else 0
        output = min(order.capabilities.output, max(1024, int(lot.output * 2) + 512) + room) if order.ai else 0
        return Gate(self.budget, self.limiter, order.price, output, self.stop, count,
                    lambda what, info: None if self.closed and what == "sent" else self.sink.note(lot, what, info), self.retries,
                    self.halt, not order.thinks, cached_price=order.capabilities.cached if order.ai else None)

    def _lane(self, lane):
        summary = None
        for lot in lane:
            if self.stop.is_set():
                raise TranslateCancelled("Traducción pausada.")
            if not self.sink.alive(lot):
                continue
            set_cancel_event(self.cancel)
            set_usage_sink(self.sink.usage)
            set_gate(self._gate(lot, self.order))
            try:
                if summary is None:
                    summary = self._summary(lot)
                (self._review if self.order.mode == "review" else self._translate)(lot, summary)
            except TranslateCancelled:
                raise
            except TranslateError as error:
                if not self.closed:
                    if error.everywhere:
                        self.halt.set()  # antes de avisar: guardar el fallo tarda, y otro hilo podría enviar
                    if not error.said:
                        self.sink.failed(lot, error)
                raise
            finally:
                set_gate(None)
                set_usage_sink(None)
                set_cancel_event(None)

    def _summary(self, lot):
        order, chapter = self.order, lot.chapter
        if chapter.id not in self.plan.contexts:
            return ""
        with self.summary_locks[chapter.id]:
            if chapter.id in self.memory:
                return self.memory[chapter.id]
            prior = self.prior.get(chapter.id)
            if prior:
                while not self.ready[prior.id].wait(0.1):
                    if self.stop.is_set():
                        raise TranslateCancelled("Traducción pausada.")
                previous = self.memory.get(prior.id) or extract(order, prior)
                chapter = dataclasses.replace(chapter, previous=previous)
            result = self._prepare_summary(order, chapter)
            self.memory[chapter.id] = result
            self.ready[chapter.id].set()
            return result

    def _prepare_summary(self, order, chapter):
        found = self.sink.summary(chapter)
        if found:
            return found
        parts = summary_parts(order, chapter)
        left = self.budget.left("requests")
        if parts and left is not None and left <= len(parts):
            self.sink.say(f"Se usa un extracto local de «{chapter.title}» para reservar peticiones para traducir.")
            return extract(order, chapter)
        if parts:
            try:
                found = chapter.previous
                for index, part in enumerate(parts):
                    if self.stop.is_set():
                        raise TranslateCancelled("Traducción pausada.")
                    found = summarize(order.engine, part, order.src, self.key, order.model, order.base,
                                      previous=found, partial=bool(index))
                self.sink.keep_summary(chapter, found)
                return found
            except TranslateCancelled:
                raise
            except TranslateError as error:
                if error.everywhere and error.kind != "presupuesto":
                    raise
                self.sink.say(f"No se pudo resumir «{chapter.title}» y se usa un extracto hecho en tu equipo.")
        return extract(order, chapter)

    def _translate(self, lot, summary):
        order = self.order
        glossary, before, style = lot_inputs(order, lot, summary, collections.ChainMap(self.known, lot.chapter.known))
        ids, seen = [u.id for u in lot.units], []

        def first(texts):
            seen.append(1)
            self.sink.received(lot, {k: t for k, t in zip(ids, texts) if t})

        stopped = None
        try:
            texts, problems = attempt(order.engine, [u.text for u in lot.units], order.src, order.dst, self.key, order.model,
                                      order.base, glossary, before, style, letters=lot.letters, polish=self.polish, first=first,
                                      note=self.sink.say)
        except TranslateError as error:
            if not error.got:
                raise
            stopped, texts = error, error.got  # lo que ya llegó se guarda; lo demás del lote queda pendiente
            problems = {} if isinstance(error, TranslateCancelled) else {n: str(error) for n, t in enumerate(texts) if not t}
        found = {k: t for k, t in zip(ids, texts) if t}
        if self.closed:
            return
        if found and not seen:
            first(texts)
        self.sink.saved(lot, found, {ids[n]: why for n, why in problems.items()})
        for unit in lot.units:
            if unit.id in found:
                self.known.update(dict.fromkeys((unit.id, *unit.twins), found[unit.id]))
        if stopped:
            stopped.said = True
            raise stopped
        if problems:  # lo demás del lote ya está guardado, y el capítulo sigue: solo se dice
            with self.lock:
                self.errors.append(failure(next(iter(problems.values())), "contenido"))
            if not found:
                raise failure(next(iter(problems.values())), "contenido")
        if order.rules.review and order.ai and found and not self.stop.is_set():
            self._review(lot, summary, [(u, found[u.id]) for u in lot.units if u.id in found])

    def _review(self, lot, summary, pairs=None):
        order = self.order.reviewing
        set_gate(self._gate(lot, order))  # con el precio de quien revisa
        pairs = pairs or [(u, u.old) for u in lot.units]
        glossary, _, style = lot_inputs(order, lot, summary)
        result = review(order.engine, [(u.text, text) for u, text in pairs], order.src, order.dst, self.key,
                        order.model, order.base, glossary, style)
        if not self.closed:
            self.sink.reviewed(lot, {u.id: (text, found) for (u, text), found in zip(pairs, result)})
