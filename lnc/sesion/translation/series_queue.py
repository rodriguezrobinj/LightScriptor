"""La cola de una serie: traduce los tomos elegidos uno tras otro, en su orden, con un tope para cada uno y otro para todos. Está
en un archivo de los datos de la aplicación: tras cerrar o un corte sigue donde quedó, y de cada tomo solo pide lo que le
falta. No cambia ningún libro: la traducción de cada tomo se revisa y se aplica en su «Traducir»."""
import contextlib
import dataclasses
import json
import threading
import traceback
from pathlib import Path

from lnc.motor.convert import BookError, counted
from lnc.motor.series import path_key, series_id
from lnc.motor.translate import Budget, flat
from lnc.motor.translate.budget import KINDS
from lnc.util import sidefiles

from . import service, store
from .exchange import NewerFile, known_elsewhere, remember_series, series_memory
from .jobs import Job, examples
from .service import open_book

WAITING, READING, RUNNING, DONE, PAUSED, BLOCKED, FAILED = ("en espera", "leyendo", "traduciendo", "terminado", "pausado",
                                                            "bloqueado", "con fallo")
NOTHING = {"requests": 0, "tokens": 0, "usd": 0.0}
GONE = "Ya no está donde estaba. Lo que gastó sigue contando en el tope de la serie."

_OPEN, _OPEN_LOCK = {}, threading.Lock()


@dataclasses.dataclass
class Volume:
    """on: va en la cola; held: pausado él solo; why: por qué está como está; limits y spent: lo más que puede gastar y lo que
    lleva gastado en esta cola; done y total: párrafos."""
    path: str
    on: bool = True
    held: bool = False
    state: str = WAITING
    why: str = ""
    done: int = 0
    total: int = 0
    limits: dict = dataclasses.field(default_factory=dict)
    spent: dict = dataclasses.field(default_factory=lambda: dict(NOTHING))

    @property
    def name(self):
        return Path(self.path).name


def open_queue(name):
    """La Queue de esa serie, la misma si ya está abierta. Lanza store.Busy si la tiene otra aplicación y OSError si no se puede
    leer."""
    with _OPEN_LOCK:
        found = _OPEN.get(series_id(name))
        if found is None:
            found = _OPEN[series_id(name)] = Queue(name)
        return found


def running():
    """Las colas que están traduciendo ahora."""
    return [queue for queue in list(_OPEN.values()) if queue.active]


def close_all(seconds=10):
    """Al salir de la aplicación: corta lo que esté en camino, deja escrito cómo quedó y suelta las colas y los libros."""
    with _OPEN_LOCK:
        for queue in _OPEN.values():
            queue.pause(cut=True)
        for queue in _OPEN.values():
            if queue.thread:
                queue.thread.join(seconds)
            if not queue.active:  # si aún trabaja, el candado se suelta al morir el proceso
                queue.guard.close()
        _OPEN.clear()
    service.close_all()


def pending(book):
    """[id] de lo que aún no tiene traducción, en el orden del libro. Lo que ya está puesto en él no cuenta."""
    with book.lock:
        said = {flat(v["text"]) for v in book.entries.values()}
        return [k for _, ids in book.layout for k in ids if k not in book.entries and flat(book.text[k]) not in said]


class Queue:
    """volumes: los tomos en su orden; chain: cada uno espera a que acabe el anterior, para contar con lo que en él se decidió;
    limits: el tope de todos juntos. error: por qué se paró. La ventana solo la mira y le manda; trabaja en su hilo."""

    def __init__(self, name):
        self.path = store.folder() / f"serie-{series_id(name)}.json"
        self.guard = store._Lock(self.path.with_suffix(".lock"))
        self.name, self.lock, self.thread, self.job, self.error = name, threading.RLock(), None, None, ""
        self.id, self.volumes, self.chain, self.limits = store.new_id(), [], True, {}
        self.stop, self.cut = threading.Event(), False
        try:
            self._load()
        except BaseException:
            self.guard.close()
            raise

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            fields = {f.name for f in dataclasses.fields(Volume)}
            volumes = [Volume(**{k: v for k, v in volume.items() if k in fields}) for volume in data["volumes"]]
            self.id, self.chain, self.limits, self.volumes = str(data["id"]), bool(data["chain"]), dict(data["limits"]), volumes
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError, AttributeError):  # escrita a mano o a medias: se aparta y se empieza otra
            sidefiles.log_error(f"Cola de la serie ilegible, apartada en {store.set_aside(self.path).name}")

    def save(self):
        """Escribe la cola. Si no se puede, sigue en memoria y error lo dice: lo traducido está en las bases de los tomos."""
        with self.lock:
            data = {"id": self.id, "series": self.name, "chain": self.chain, "limits": self.limits,
                    "volumes": [dataclasses.asdict(v) for v in self.volumes]}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                sidefiles.write_json(self.path, data)
            except OSError as e:
                self.error = f"No se pudo guardar la cola: {e.strerror or e}."

    @property
    def active(self):
        return bool(self.thread and self.thread.is_alive())

    def close(self):
        """La ventana ya no la mira: si no está trabajando, la suelta."""
        with _OPEN_LOCK:
            if not self.active and _OPEN.get(series_id(self.name)) is self:
                del _OPEN[series_id(self.name)]
                self.guard.close()

    def spent(self):
        return {kind: sum(v.spent.get(kind, 0) for v in self.volumes) for kind in KINDS}

    # Lo que se elige
    def arrange(self, paths):
        """Pone los tomos que hay hoy: los nuevos, al final y sin elegir; los que ya no están, fuera. Uno que gastó se queda, sin
        elegir: lo suyo cuenta en el tope de la serie."""
        with self.lock:
            here = {path_key(p): str(p) for p in paths}
            known = [v for v in self.volumes if path_key(v.path) in here or v.spent.get("requests")]
            for volume in known:
                if path_key(volume.path) not in here:
                    volume.on, volume.why = False, GONE
                elif volume.why == GONE:  # ha vuelto
                    volume.why = ""
            have = {path_key(v.path) for v in known}
            self.volumes = known + [Volume(p, on=False) for k, p in here.items() if k not in have]

    def include(self, volume, on):
        """Lo mete en la cola o lo saca. Al volver a meter uno terminado se mira otra vez si le falta algo."""
        volume.on, volume.state, volume.why = on, WAITING, ""
        self.save()

    def move(self, volume, step):
        with self.lock:
            n = self.volumes.index(volume)
            to = max(0, min(len(self.volumes) - 1, n + step))
            self.volumes.insert(to, self.volumes.pop(n))
        self.save()

    def hold(self, volume, on):
        """Pausa ese tomo y solo ese, o deja de pausarlo. Si se está traduciendo, lo que está en camino se espera y se guarda."""
        with self.lock:
            volume.held = on
            if volume.state in (WAITING, PAUSED):
                volume.state = PAUSED if on else WAITING
            if on and self.job and volume.state == RUNNING:
                self.job.pause()
        self.save()

    def pause(self, cut=False):
        """Para toda la cola. Lo que está en camino se espera y se guarda; con cut, se corta."""
        with self.lock:
            self.stop.set()
            self.cut = self.cut or cut
            if self.job:
                (self.job.cancel if cut else self.job.pause)()

    # Trabajar
    def start(self, order, api_key, load):
        """order: el pedido sin lo que es de cada tomo; load(ruta, stop) da lo de sesion.series.to_translate, o None si se paró."""
        if self.active:
            return
        self.stop.clear()
        self.cut, self.error = False, ""
        self.thread = threading.Thread(target=self._run, args=(order, api_key, load), daemon=True, name="cola-serie")
        self.thread.start()

    def _set(self, volume, state, why=""):
        with self.lock:
            volume.state, volume.why = state, why
        self.save()

    def _next(self):
        """El tomo que toca ahora, o None. A los que esperan a otro les deja dicho a cuál."""
        before, found = "", None
        with self.lock:
            for volume in self.volumes:
                if not volume.on or volume.state == DONE:
                    continue
                if before:
                    volume.state, volume.why = BLOCKED, f"Espera a «{before}», que no ha terminado."
                elif volume.held:
                    volume.state, volume.why = PAUSED, ""
                elif volume.state == BLOCKED:
                    volume.state, volume.why = WAITING, ""
                if found is None and volume.state == WAITING and not self.stop.is_set():
                    found = volume
                if self.chain:
                    before = before or volume.name
        self.save()
        return found

    def _run(self, order, api_key, load):
        try:
            for volume in self.volumes:
                if volume.state in (READING, RUNNING):  # un corte: lo gastado de verdad está en su base, no en este archivo
                    with contextlib.suppress(OSError, store.Busy, store.Newer, NewerFile), self._opened(volume) as book:
                        self._count(volume, book)
                if volume.state != DONE:
                    volume.state, volume.why = WAITING, ""
            budget = Budget(**{k: v for k, v in self.limits.items() if v}, spent=self.spent())
            while volume := self._next():
                self._set(volume, READING)
                try:
                    self._one(volume, budget, order, api_key, load)
                except (BookError, OSError) as e:
                    self._set(volume, FAILED, str(getattr(e, "strerror", "") or e))
                except store.Busy:
                    self._set(volume, FAILED, "Otra ventana de LightScriptor tiene abierta su traducción.")
                except (store.Newer, NewerFile):
                    self._set(volume, FAILED, "Su traducción la guardó una versión más nueva de la aplicación.")
                finally:
                    with self.lock:
                        self.job = None
        except Exception as e:
            sidefiles.log_error(traceback.format_exc())
            self.error = f"Fallo inesperado en la cola: {e or type(e).__name__}"
            self.stop.set()
            self._next()

    @contextlib.contextmanager
    def _opened(self, volume):
        book = open_book(volume.path)
        try:
            yield book
        finally:
            book.close()

    def _count(self, volume, book):
        """Lo gastado en ese tomo por los trabajos de esta cola, según su base."""
        volume.spent = dict(NOTHING)
        for job in book.store.jobs(10_000):
            if job["limits"].get("queue") == self.id:
                for kind in KINDS:
                    volume.spent[kind] += job["spent"][kind]

    def _one(self, volume, budget, order, api_key, load):
        """Traduce lo que le falta a un tomo y deja su estado."""
        data = load(volume.path, self.stop)
        if data is None:
            self._set(volume, PAUSED)
            return
        with self._opened(volume) as book:
            if book.jobs:
                self._set(volume, FAILED, "Tiene un trabajo en marcha en su ventana «Traducir».")
                return
            if not book.layout:  # abierto en su ventana, sus párrafos ya están colocados, y quizá más al día
                book.place(data["sections"])
            book.languages(order.src, order.dst)
            known = known_elsewhere(book, series_memory(book.pdf, data["series"]), pending(book), order.dst)
            with book.lock:  # lo que se escribiera a mano mientras se buscaba, manda
                known = {k: v for k, v in known.items() if k not in book.entries}
                if known:
                    book.put(known)
            waits = book.store.away()
            left, away = pending(book), book.store.unknown() | waits
            wanted, state, error = [k for k in left if k not in away], "terminado", ""
            volume.total, volume.done = len(book.text), len(book.text) - len(left)
            if wanted:
                mine = dataclasses.replace(order, glossary=tuple(tuple(pair) for pair in data["glossary"]),
                                           style=order.style | data["style"] | {"examples": examples(book)})
                with self.lock:
                    job = self.job = Job(book, mine, wanted, api_key, {k: v for k, v in volume.limits.items() if v}, volume.spent,
                                         budget, queue_id=self.id)
                    if self.stop.is_set() or volume.held:
                        job.pause()
                self._set(volume, RUNNING)
                job.start()
                state, error = self._follow(volume, job)
                self._count(volume, book)
                remember_series(volume.path, data["series"])
                if job.fatal:  # al tomo siguiente le pasaría igual
                    self.error = error
                    self.stop.set()
                left = pending(book)
                volume.done = volume.total - len(left)
            if not left:
                self._set(volume, DONE)
            elif state in ("pausado", "cancelado"):
                self._set(volume, PAUSED)
            elif waits & set(left) and not error and not (away - waits) & set(left):
                self._set(volume, PAUSED, "Tiene un envío aplazado sin recoger: hazlo en su «Traducir…» con «Consultar ahora».")
            else:
                doubt = len(away & set(left))
                self._set(volume, FAILED, error or f"{counted(doubt, 'párrafo se envió', 'párrafos se enviaron')} y no consta su "
                                                   "respuesta: ábrelo en «Traducir» para decidir si se piden otra vez.")

    def _follow(self, volume, job):
        """Los sucesos del trabajo hasta que acaba. Devuelve cómo acabó y su fallo."""
        while True:
            kind, *data = job.events.get()
            if kind == "done":
                volume.done += len(data[0])
            elif kind == "usage":  # aproximado, para verlo avanzar: al acabar se cuenta en su base
                volume.spent = {"requests": volume.spent["requests"] + 1, "tokens": volume.spent["tokens"] + data[0] + data[1],
                                "usd": volume.spent["usd"] + (data[2] or 0)}
            elif kind == "log":
                sidefiles.log_error(data[0])
            elif kind == "end":
                return data
