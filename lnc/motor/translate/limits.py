"""Turnos para hablar con un motor, compartidos por todos los trabajos que lo usan: cuántas peticiones van a la vez, cuántas
por minuto y cuánto espera todo el mundo cuando el servidor dice basta."""
import collections
import random
import threading
import time

from .transport import TranslateCancelled

WINDOW = 60  # segundos de los topes por minuto


class Limiter:
    """most: peticiones a la vez como mucho; start: con cuántas se empieza (sube sola si todo va bien y baja a la mitad si
    el servidor se satura). rpm y tpm: peticiones y tokens por minuto, si la cuenta los tiene. clock y pause se cambian en
    las pruebas."""

    def __init__(self, most=3, start=None, rpm=None, tpm=None, clock=time.monotonic, pause=None, spread=random.random):
        self.most, self.allowed, self.rpm, self.tpm = most, float(min(start or most, most)), rpm, tpm
        self.active, self.peak, self.not_before, self.cuts = 0, 0, 0.0, 0
        self.recent, self.usual, self.troubles = collections.deque(), 0.0, 0
        self.turn, self.clock, self.spread = threading.Condition(), clock, spread
        self.pause = pause or (lambda seconds: self.turn.wait(seconds))

    def _delay(self, tokens):
        """Segundos hasta que se pueda enviar algo de ese tamaño."""
        now = self.clock()
        while self.recent and now - self.recent[0][0] >= WINDOW:
            self.recent.popleft()
        delay = self.not_before - now
        if self.recent and self.rpm and len(self.recent) >= self.rpm:
            delay = max(delay, self.recent[-self.rpm][0] + WINDOW - now)
        if self.recent and self.tpm and sum(t for _, t in self.recent) + tokens > self.tpm:
            delay = max(delay, self.recent[0][0] + WINDOW - now)
        return delay

    def enter(self, stop=None, tokens=0):
        """Espera su turno. stop se mira después de tenerlo: un fallo de otro mientras se esperaba también cuenta."""
        with self.turn:
            while True:
                if stop is not None and stop.is_set():
                    raise TranslateCancelled("Traducción pausada.")
                delay = self._delay(tokens)
                if delay <= 0 and self.active < max(1, int(self.allowed)):
                    self.active += 1
                    self.peak = max(self.peak, self.active)
                    self.recent.append((self.clock(), tokens))
                    return self.clock()
                self.pause(min(delay, 0.5) if delay > 0 else 0.5)

    def leave(self, begun, ok=True, busy=False, wait=None):
        """Deja el turno. busy: el servidor dijo que hay demasiadas peticiones; wait: los segundos que pidió esperar."""
        with self.turn:
            now = self.clock()
            self.active -= 1
            if ok:
                took = now - begun
                steady = not self.usual or took <= 2 * self.usual  # si tarda más con más a la vez, no se sube
                self.usual = took if not self.usual else 0.8 * self.usual + 0.2 * took
                self.troubles = 0
                if steady:
                    self.allowed = min(self.most, self.allowed + 1 / max(1.0, self.allowed))
            else:
                if busy and now >= self.not_before:  # varias a la vez dan el mismo aviso: se baja una vez
                    self.allowed = max(1.0, self.allowed / 2)
                    self.cuts += 1
                self.troubles += 1
                # La dispersión evita que varias aplicaciones de la misma cuenta vuelvan a la vez
                rest = wait if wait is not None else min(60, 2 ** self.troubles) * (1 + self.spread() / 4)
                self.not_before = max(self.not_before, now + rest)
            self.turn.notify_all()

    def resize(self, most):
        with self.turn:
            self.most = most
            self.allowed = min(self.allowed, float(most))


_SHARED, _LOCK = {}, threading.Lock()


def limiter_for(engine, base="", most=3, start=None, rpm=None, tpm=None):
    """El Limiter de ese motor y esa dirección: el mismo para todos los libros abiertos. La clave no forma parte de su
    nombre: hay una por motor."""
    with _LOCK:
        found = _SHARED.get((engine, base))
        if found is None:
            found = _SHARED[engine, base] = Limiter(most, start, rpm, tpm)
        else:
            found.resize(most)
            found.rpm, found.tpm = rpm, tpm
        return found


def forget_limiters():
    """Para las pruebas: cada una empieza sin las esperas de la anterior."""
    with _LOCK:
        _SHARED.clear()
