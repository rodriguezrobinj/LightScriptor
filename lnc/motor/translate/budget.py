"""Lo que un trabajo puede gastar. Cada envío reserva antes su peor caso y, al volver, deja lo que gastó de verdad: varios
hilos a la vez nunca pasan del tope. Si no se sabe si se cobró, la reserva se queda."""
import dataclasses
import math
import threading

from .extras import count_tokens, extract_cache, extract_usage
from .transport import RETRIES, TranslateCancelled, failure

FREE = (0.0, 0.0)
KINDS = ("requests", "tokens", "usd")


@dataclasses.dataclass
class Hold:
    tokens: int
    usd: float | None
    open: bool = True


def cost(price, tokens_in, tokens_out, cached_price=None, cache_read=0, cache_write=0):
    """USD de ese uso, o None si no se sabe el precio. price: (entrada, salida) por millón; cached_price: entrada leída
    de la caché del proveedor por millón; cache_write: entrada guardada en caché efímera (1,25×)."""
    if price is None:
        return None
    if cached_price is None or not (cache_read or cache_write):
        return (tokens_in * price[0] + tokens_out * price[1]) / 1_000_000
    read = min(tokens_in, max(0, cache_read))
    write = min(tokens_in - read, max(0, cache_write))
    fresh = tokens_in - read - write
    return (fresh * price[0] + read * cached_price + write * price[0] * 1.25 + tokens_out * price[1]) / 1_000_000


class Budget:
    """requests, tokens y usd: los topes (None, sin tope). spent: lo ya gastado en otra sesión del mismo trabajo. above: el
    tope de toda la serie, que también se tiene que cumplir."""

    def __init__(self, requests=None, tokens=None, usd=None, spent=None, above=None):
        self.limits = {"requests": requests, "tokens": tokens, "usd": usd}
        self.used = {"requests": 0, "tokens": 0, "usd": 0.0} | (spent or {})
        self.held = {"requests": 0, "tokens": 0, "usd": 0.0}
        self.above, self.lock = above, above.lock if above else threading.Condition(threading.RLock())

    def chain(self):
        return [self, *(self.above.chain() if self.above else [])]

    @property
    def strict(self):
        """¿Hay un tope que obliga a limitar también la respuesta?"""
        return any(b.limits["tokens"] is not None or b.limits["usd"] is not None for b in self.chain())

    def left(self, kind):
        """Lo que queda de ese tope, el menor de los dos; None sin tope."""
        with self.lock:
            found = [b.limits[kind] - b.used[kind] - b.held[kind] for b in self.chain() if b.limits[kind] is not None]
            return min(found) if found else None

    def _full(self, need):
        """¿No cabe ahora por lo que otros hilos tienen apartado, aunque quizá quepa cuando vuelvan?"""
        return any(b.held["requests"] and b.used[k] + b.held[k] + need[k] > b.limits[k] + 1e-9 >= b.used[k] + need[k]
                   for b in self.chain() for k in KINDS if b.limits[k] is not None and need[k] is not None)

    def reserve(self, tokens, usd, stop=None):
        """Aparta el peor caso de un envío, o TranslateError si no cabe. Comprobar y apartar van juntos bajo el candado. Si
        lo que falta lo tiene apartado otra petición en camino, espera a ver cuánto gastó de verdad."""
        need = {"requests": 1, "tokens": tokens, "usd": usd}
        with self.lock:
            while self._full(need):
                if stop is not None and stop.is_set():
                    raise TranslateCancelled("Traducción pausada.")
                self.lock.wait(0.5)
            for b in self.chain():
                whose = "de la serie" if b is not self else "de este trabajo"
                for kind in KINDS:
                    limit = b.limits[kind]
                    if limit is None:
                        continue
                    if need[kind] is None:
                        raise failure("Hay un tope de dinero y no se sabe el precio de este modelo: quita el tope, pon uno de "
                                      "tokens o elige otro modelo.", "presupuesto")
                    if b.used[kind] + b.held[kind] + need[kind] > limit + 1e-9:
                        what = {"requests": f"{limit} peticiones", "tokens": f"{limit:,} tokens".replace(",", "."),
                                "usd": f"{limit:.2f} USD".replace(".", ",")}[kind]
                        raise failure(f"Se alcanzó el presupuesto {whose} ({what}). Lo traducido está guardado: súbelo en "
                                      f"«Plan y presupuesto…» para continuar.", "presupuesto", detail="" if b is self else "serie")
            for b in self.chain():
                for kind in KINDS:
                    b.held[kind] += need[kind] or 0
        return Hold(tokens, usd)

    def settle(self, hold, tokens=0, usd=0.0):
        """Cambia la reserva por lo gastado de verdad."""
        self._close(hold, {"requests": 1, "tokens": tokens, "usd": usd or 0.0})

    def free(self, hold):
        """Seguro que no se cobró: la reserva vuelve. La petición cuenta igual."""
        self._close(hold, {"requests": 1, "tokens": 0, "usd": 0.0})

    def keep(self, hold):
        """No se sabe si se cobró: cuenta como gastada."""
        self._close(hold, {"requests": 1, "tokens": hold.tokens, "usd": hold.usd or 0.0})

    def _close(self, hold, spent):
        with self.lock:
            if not hold.open:
                return
            hold.open = False
            for b in self.chain():
                for kind, held in (("requests", 1), ("tokens", hold.tokens), ("usd", hold.usd or 0.0)):
                    b.held[kind] -= held
                    b.used[kind] += spent[kind]
                if not b.held["requests"]:  # sin envíos abiertos no hay nada apartado, tampoco el resto de sumar y restar decimales
                    b.held.update(tokens=0, usd=0.0)
            self.lock.notify_all()


class Gate:
    """La única salida de un trabajo hacia un motor: cada envío HTTP pasa por aquí (transport._request). Espera turno, reserva
    dinero, apunta el envío antes de hacerlo y su resultado después.

    price: (entrada, salida) por millón, o None si no se sabe. most_output: tokens de respuesta que se piden como mucho;
    solo se manda con un tope que cuidar. count: cómo se mide un texto (los motores que cobran por letras, con len). note:
    recibe ("sent", …) y ("answered", …); si falla, no se envía. halt: se enciende al ver un fallo que es de todos, antes de
    soltar el turno: si no, otro hilo enviaría en ese hueco. calm: se le pide al modelo que no razone."""

    def __init__(self, budget=None, limiter=None, price=None, output=8192, stop=None, count=count_tokens, note=None,
                 retries=RETRIES, halt=None, calm=False, cached_price=None):
        self.budget, self.limiter, self.price, self.stop = budget or Budget(), limiter, price, stop
        self.output, self.count, self.note, self.retries, self.halt, self.calm = output, count, note, retries, halt, calm
        self.cached_price = cached_price
        self.most_output = output if self.budget.strict and count is count_tokens else None

    def enter(self, name, model, sent):
        tokens = sum(self.count(text) for text in sent if text)
        # shortcut: la cuenta de tokens es aproximada y con un tope se aparta el doble; un modelo que contara aún más se
        # pasaría en esa sola petición. Con el tokenizador de cada uno sobraría el margen
        worst = tokens if self.count is not count_tokens else math.ceil(tokens * (2 if self.budget.strict else 1.35)) + 50
        reply = self.output if self.count is count_tokens else 0
        begun = self.limiter.enter(self.stop, tokens) if self.limiter else 0
        try:
            hold = self.budget.reserve(worst + reply, cost(self.price, worst, reply), self.stop)
        except BaseException:
            self._turn_over(begun)
            raise
        try:
            if self.stop is not None and self.stop.is_set():
                raise TranslateCancelled("Traducción pausada.")
            ref = self.note("sent", {"model": model, "tokens": hold.tokens, "usd": hold.usd}) if self.note else None
        except BaseException:
            with self.budget.lock:  # no salió nada: ni siquiera cuenta como petición
                self.budget.free(hold)
                for b in self.budget.chain():
                    b.used["requests"] -= 1
            self._turn_over(begun)
            raise
        return begun, hold, tokens, ref

    def _turn_over(self, begun):
        """Devuelve un turno que no se llegó a usar."""
        if self.limiter:
            with self.limiter.turn:
                self.limiter.active -= 1
                self.limiter.turn.notify_all()

    def leave(self, ticket, data=None, free=False, busy=False, wait=None, error="", fatal=False):
        begun, hold, tokens, ref = ticket
        if fatal and self.halt:
            self.halt.set()
        spent = {"input": 0, "output": 0, "usd": 0.0, "known": False}
        if data is not None:
            known = extract_usage(data)
            used = known if any(known) else (tokens, self._reply_tokens(data))
            read_tok, write_tok = extract_cache(data) if any(known) else (0, 0)
            spent = {"input": used[0], "output": used[1],
                     "usd": cost(self.price, *used, self.cached_price, read_tok, write_tok), "known": any(known)}
            self.budget.settle(hold, sum(used), spent["usd"])
        elif free:
            self.budget.free(hold)
        else:
            self.budget.keep(hold)
            spent |= {"input": hold.tokens, "usd": hold.usd}
        if self.limiter:
            self.limiter.leave(begun, ok=data is not None, busy=busy, wait=wait)
        if self.note:
            self.note("answered", {"ref": ref, "ok": data is not None, "free": free, "error": error} | spent)

    def _reply_tokens(self, data):
        """Lo que ocupa la respuesta cuando la API no dice cuánto cobró."""
        if self.count is not count_tokens or not isinstance(data, dict):
            return 0
        try:
            return self.count(str(data["choices"][0]["message"]["content"] if "choices" in data else data["content"]))
        except (KeyError, IndexError, TypeError):
            return 0
