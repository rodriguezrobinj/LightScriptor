"""La cola de las recetas: lleva cada tomo por las etapas de la suya, uno tras otro. Está en un archivo de los datos de la aplicación:
tras cerrar o un corte sigue donde quedó. Nadie la espera: trabaja en su hilo y la ventana solo la mira."""
import contextlib
import dataclasses
import datetime
import hashlib
import json
import threading
import traceback
from pathlib import Path

from lnc.motor import convert, translate
from lnc.motor.convert import BookError
from lnc.motor.series import path_key
from lnc.motor.translate import key
from lnc.motor.translate.budget import KINDS
from lnc.motor.translate.conditions import publication_notice
from lnc.util import sidefiles
from lnc.util.system import disk_reason

from ..translation import series_queue, store
from ..translation.exchange import NewerFile
from ..translation.jobs import order_from
from ..work import apart
from . import model, stages

WAITING, RUNNING, REVIEW, DONE, PARTIAL, FAILED, PAUSED = ("en espera", "en marcha", "espera tu revisión", "terminado",
                                                          "terminado con fallos", "con fallo", "en pausa")
OVER = (DONE, PARTIAL, FAILED, REVIEW)
LINES, MADE = 200, 5000  # renglones de registro por tomo; archivos propios que se recuerdan


def _real(path):
    """path_key del archivo de verdad: el mismo puede llegar por un nombre corto de Windows o por un acceso a su carpeta."""
    return path_key(Path(path).resolve())


@dataclasses.dataclass
class Item:
    """Un tomo con su receta. approved: las paradas que ya se dieron por buenas; outputs: {formato: {"path", "stat", "stamp"}}; seen: lo
    que enseñó la última parada o simulación."""
    path: str
    name: str
    recipe: dict
    folder: str = ""
    state: str = WAITING
    stage: str = ""
    why: str = ""
    title: str = ""
    series: str = ""
    volume: str = ""
    approved: list = dataclasses.field(default_factory=list)
    outputs: dict = dataclasses.field(default_factory=dict)
    checks: dict = dataclasses.field(default_factory=dict)
    fixes: dict = dataclasses.field(default_factory=dict)
    spent: dict = dataclasses.field(default_factory=lambda: dict(series_queue.NOTHING))
    seen: dict = dataclasses.field(default_factory=dict)
    log: list = dataclasses.field(default_factory=list)

    @property
    def id(self):
        return hashlib.sha1(f"{path_key(self.path)}|{self.name}".encode()).hexdigest()[:12]

    def note(self, text):
        self.log = [*self.log, [datetime.datetime.now().isoformat(" ", "seconds"), text]][-LINES:]


def _queue_name(recipe_name):
    """Cada receta lleva su cuenta de lo gastado en una cola de traducción propia."""
    return f"receta-{hashlib.sha1(recipe_name.encode()).hexdigest()[:10]}"


def engine_for(prefs, recipe):
    """(Order, clave) para traducir con la receta y lo guardado en Opciones. BookError si falta algo o si puede gastar sin tope."""
    prefs = prefs if isinstance(prefs, dict) else {}
    name = recipe["engine"] or prefs.get("engine") or ""
    info = translate.ENGINES.get(name)
    if not info:
        raise BookError("Elige un motor de traducción en la receta o en Opciones.")
    secret = translate.unprotect(str((prefs.get("keys") or {}).get(name) or "")).strip()
    if info.get("key") and not secret:
        raise BookError(f"Falta la clave de {name}: ponla en Opciones → Traducción.")
    order = order_from(prefs, name, recipe["model"] or (prefs.get("models") or {}).get(name) or info.get("model", ""),
                       prefs.get("base") or info.get("base", ""), recipe["src"], recipe["dst"])
    if order.price != (0.0, 0.0) and not info.get("custom") and not (recipe["limits"] or recipe["total"]):
        raise BookError(f"{name} puede cobrar: pon un tope de peticiones, tokens o dinero en la receta.")
    return order, secret


def cost(texts, recipe, prefs):
    """Lo que falta por traducir y lo que costaría, en una frase."""
    said = convert.counted(len(texts), "párrafo") + " sin traducir"
    if not texts:
        return "todo está ya traducido"
    order, _ = engine_for(prefs, recipe)
    price = order.price
    if price is None:
        return f"{said} · {order.engine}, precio desconocido"
    if order.ai:
        tokens = sum(map(translate.count_tokens, texts))
        usd = (tokens * 1.4 * price[0] + tokens * 1.25 * price[1]) / 1e6  # con la instrucción y el contexto de cada lote
    else:
        usd = sum(map(len, texts)) * price[0] / 1e6
    return f"{said} · {order.engine} · " + ("gratis" if not usd else f"aprox. {usd:.3f} USD".replace(".", ","))


class Runs:
    """items: los tomos en su orden. work: quien corre una función en otro proceso (work.apart). when: a qué hora empieza sola; daily:
    si se repite cada día. Lanza store.Busy si la cola la tiene otra aplicación."""

    def __init__(self, name="cola", work=apart, *, authorize=None):
        self.authorize = authorize
        self.file = sidefiles.SETTINGS.parent / "recetas" / f"{name}.json"
        self.guard = store._Lock(self.file.with_suffix(".lock"))
        self.name, self.work, self.lock, self.thread, self.error = name, work, threading.RLock(), None, ""
        self.items, self.made, self.others, self.when, self.daily = [], [], set(), "", False
        self.stop, self.cut, self.paused, self.engine = threading.Event(), threading.Event(), False, None
        try:
            self._load()
        except BaseException:
            self.guard.close()
            raise

    def _load(self):
        # shortcut: lo que escriba otra cola con esta ya abierta no se sabe hasta reabrirla; leerlas en cada vistazo si llega a pasar
        for other in self.file.parent.glob("*.json"):
            if other != self.file:
                with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                    self.others.update(json.loads(other.read_text(encoding="utf-8"))["made"])
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            fields = {f.name for f in dataclasses.fields(Item)}
            items = [Item(**{k: v for k, v in item.items() if k in fields}) for item in data["items"]]
            self.made, self.when, self.daily = [str(p) for p in data["made"]], str(data["when"]), data["daily"] is True
        except FileNotFoundError:
            return
        except (ValueError, KeyError, TypeError, AttributeError):  # escrita a mano o a medias: se aparta y se empieza otra
            sidefiles.log_error(f"Cola de recetas ilegible, apartada en {store.set_aside(self.file).name}")
            return
        for item in items:
            item.recipe = model.clean(item.recipe)
            if item.state == RUNNING:  # un corte
                item.state, item.why = WAITING, ""
        self.items = items

    def save(self):
        with self.lock:
            data = {"items": [dataclasses.asdict(i) for i in self.items], "made": self.made[-MADE:], "when": self.when, "daily": self.daily}
            try:
                self.file.parent.mkdir(parents=True, exist_ok=True)
                sidefiles.write_json(self.file, data)
            except OSError as e:
                self.error = f"No se pudo guardar la cola: {disk_reason(e)}."

    @property
    def active(self):
        return bool(self.thread and self.thread.is_alive())

    def close(self, seconds=10):
        """Al salir: corta lo que esté en camino, deja escrito cómo quedó y suelta la cola."""
        self.pause(cut=True)
        if self.thread:
            self.thread.join(seconds)
        if not self.active:
            self.guard.close()

    def spent(self):
        return {kind: sum(i.spent.get(kind, 0) for i in self.items) for kind in KINDS}

    # Lo que se elige
    def add(self, paths, name, recipe, folder=""):
        """Pone tomos con una receta. Uno que ya estaba con ella se repite con la receta de ahora: solo se rehace lo que cambie."""
        added = []
        with self.lock:
            for path in dict.fromkeys(str(p) for p in paths):
                new = Item(path, name, dict(recipe), str(folder or recipe["out"]))
                old = next((i for i in self.items if i.id == new.id), None)
                if old is None:
                    self.items.append(new)
                elif old.state != RUNNING:
                    old.recipe, old.folder = new.recipe, new.folder
                    self._again(old)
                added.append(old or new)
        self.save()
        return added

    def _again(self, item):
        item.state, item.why, item.stage, item.approved = WAITING, "", "", []

    def again(self, item):
        with self.lock:
            if item.state != RUNNING:
                self._again(item)
        self.save()

    def approve(self, item):
        """La persona da por buena la parada en la que está: sigue con la etapa siguiente."""
        with self.lock:
            if item.state == REVIEW:
                item.approved = [*item.approved, item.stage]
                item.note(f"Revisado: {model.GATES[item.stage]}")
                item.state, item.why = WAITING, ""
        self.save()

    def hold(self, item, on):
        with self.lock:
            if on and item.state == WAITING:
                item.state = PAUSED
            elif not on and item.state == PAUSED:
                item.state, item.why = WAITING, ""
        self.save()

    def move(self, item, step):
        with self.lock:
            n = self.items.index(item)
            self.items.insert(max(0, min(len(self.items) - 1, n + step)), self.items.pop(n))
        self.save()

    def remove(self, item):
        """Lo quita de la cola. Sus archivos se quedan, y se recuerda que son de aquí."""
        with self.lock:
            if item.state != RUNNING:
                self.items.remove(item)
        self.save()

    def pause(self, cut=False):
        """No empieza nada más; lo que está en marcha se acaba, o se corta con cut."""
        self.paused = True
        if cut:
            self.cut.set()
        self.stop.set()

    def ours(self, path):
        """¿Lo ha escrito una receta? Una carpeta vigilada no debe volver a convertirlo. Un texto no lleva la marca de la aplicación: si un
        corte dejó uno sin apuntar, se le conoce por llamarse como un tomo de la cola."""
        here, path = _real(path), Path(path)
        stem, texts = path.stem.removesuffix(" (LNC)"), {fmt for fmt in ("html", "md", "txt") if path.suffix.lower() == "." + fmt}
        with self.lock:
            return here in self.others or here in self.made or any(
                texts & set(i.recipe["formats"]) and Path(i.path).stem == stem and _real(i.path) != here
                and _real(path.parent) == _real(i.folder or Path(i.path).parent) for i in self.items)

    def wrote(self, path):
        """Apunta como de aquí un archivo que no es la salida de un tomo: el informe."""
        self.made.append(_real(path))
        self.save()

    def schedule(self, time_, daily=False, now=None):
        """A las «HH:MM», hoy o mañana si ya pasó. "" quita el horario."""
        if time_:
            now = now or datetime.datetime.now()
            hour, minute = map(int, time_.split(":"))
            when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            time_ = (when if when > now else when + datetime.timedelta(days=1)).isoformat()
        self.when, self.daily = time_, bool(time_) and daily
        self.save()

    def due(self, now=None):
        """¿Toca empezar por horario? Lo deja puesto para mañana, o quitado. Cada día repasa también lo terminado: lo que no haya cambiado
        no se vuelve a escribir."""
        now = now or datetime.datetime.now()
        try:
            when = datetime.datetime.fromisoformat(self.when) if self.when else None
        except ValueError:
            when = None
        if not when or when > now or self.active:
            return False
        if self.daily:
            for item in self.items:
                if item.state in (DONE, PARTIAL, FAILED):
                    self._again(item)
            self.schedule(when.strftime("%H:%M"), True, now)
        else:
            self.schedule("")
        return True

    # Trabajar
    def start(self, prefs=None):
        """prefs: lo guardado en Opciones para traducir."""
        if self.active:
            return
        self.stop.clear()
        self.cut.clear()
        self.paused, self.error = False, ""
        self.thread = threading.Thread(target=self._run, args=(prefs or {},), daemon=True, name="recetas")
        self.thread.start()

    def _set(self, item, state, why="", stage=None):
        with self.lock:
            item.state, item.why = state, why
            if stage is not None:
                item.stage = stage
            if state in OVER or why:
                item.note(f"{state.capitalize()}{f': {why}' if why else ''}")
        self.save()

    def _run(self, prefs):
        try:
            while not self.stop.is_set():
                with self.lock:
                    item = next((i for i in self.items if i.state == WAITING), None)
                if item is None:
                    break
                try:
                    self._one(item, prefs)
                except (BookError, OSError) as e:
                    self._set(item, FAILED, disk_reason(e))
                except store.Busy:
                    self._set(item, FAILED, "Otra ventana de LightScriptor tiene abierta su traducción.")
                except (store.Newer, NewerFile):
                    self._set(item, FAILED, "Su traducción la guardó una versión más nueva de la aplicación.")
                if item.state == RUNNING and self.stop.is_set():  # se paró a medias
                    self._set(item, WAITING, "", "")
                elif item.state == RUNNING:  # sin esto volvería a tocarle siempre
                    self._set(item, FAILED, "Se paró sin terminar: vuelve a ponerlo en marcha.")
        except Exception as e:
            sidefiles.log_error(traceback.format_exc())
            self.error = f"Fallo inesperado en la cola: {e or type(e).__name__}"

    def forget_spent(self, name):
        """Pone a cero lo que cuenta en el tope de esa receta: hasta entonces se suma de un día para otro."""
        queue = series_queue.open_queue(_queue_name(name))
        try:
            if queue.active:
                return
            queue.volumes, queue.id = [], store.new_id()
            queue.save()
        finally:
            queue.close()
        with self.lock:
            for item in self.items:
                if item.name == name:
                    item.spent = dict(series_queue.NOTHING)
        self.save()

    def _taken(self, item):
        """Lo que ese tomo no puede pisar: los libros de la cola y lo que sacaron los demás."""
        with self.lock:
            return [i.path for i in self.items] + [o["path"] for i in self.items if i is not item for o in i.outputs.values()]

    def _gate(self, item, stage, prefs, found=None):
        """¿Hay que esperar a una persona aquí? Deja apuntado lo que tiene que mirar."""
        if stage not in item.recipe["review"] or stage in item.approved:
            return False
        if stage != "traducir":
            seen = self.work(stages.look, item.path, item.recipe, item.folder, found, self._taken(item), item.outputs, stop=self.cut)
            if seen is None:
                return True
            if seen["waiting"] is not None:  # el texto del libro no se guarda en la cola
                seen["cost"], seen["waiting"] = cost(seen["waiting"], item.recipe, prefs), None
            item.seen = seen
        self._set(item, REVIEW, model.GATES[stage], stage)
        return True

    def _one(self, item, prefs):
        recipe = item.recipe = model.clean(item.recipe)
        if wrong := model.problems(recipe):
            raise BookError(" ".join(wrong))
        if not Path(item.path).exists():
            raise BookError("El archivo ya no está donde estaba.")
        self._set(item, RUNNING, "", "importar")
        found = None
        if "traducir" in recipe["stages"]:
            order, secret = engine_for(prefs, recipe)
            if "limpiar" in recipe["stages"] and self._gate(item, "limpiar", prefs):
                return
            self._set(item, RUNNING, "", "traducir")
            if self.authorize:
                self.authorize(order, secret)
            found = self._translate(item, order, secret)
            if found is None or self._gate(item, "traducir", prefs):
                return
        if self._gate(item, "exportar", prefs, found) or self.cut.is_set():
            return
        self._set(item, RUNNING, "", "exportar")
        made = self.work(stages.produce, item.path, recipe, item.folder, found, item.outputs, self._taken(item), item.checks, stop=self.cut)
        if made is None:
            self._sweep(item)
            return
        self._finish(item, made)

    def _finish(self, item, made):
        with self.lock:
            item.title, item.series, item.volume = made["title"], made["series"], made["volume"]
            item.outputs, item.checks, item.fixes = made["outputs"], made["checks"], made["fixes"]
            self.made = list(dict.fromkeys([*self.made, *(_real(o["path"]) for o in made["outputs"].values())]))
            for before, after in made["changes"]:
                item.note(f"«{before}» → «{after}»" if after else f"Quitado: «{before}»")
            for note in made["notes"]:
                item.note(note)
            for fmt, output in made["outputs"].items():
                if not made["stopped"] and fmt not in made["failed"]:
                    item.note(f"{model.FORMATS[fmt]}: {Path(output['path']).name}" + (" (igual que antes)" if fmt in made["kept"] else ""))
        failed = " · ".join(f"{model.FORMATS[fmt]}: {why}" for fmt, why in made["failed"].items())
        if made["stopped"]:
            self._set(item, FAILED, made["stopped"], "validar")
        elif failed:
            self._set(item, FAILED if len(made["failed"]) == len(item.recipe["formats"]) else PARTIAL, failed)
        else:
            self._set(item, DONE, "", "")

    def _sweep(self, item):
        """Quita lo que quedara a medio escribir al cortar el proceso."""
        folder = Path(item.folder or Path(item.path).parent)
        for fmt in item.recipe["formats"]:
            for target in {stages._target(item.path, fmt, item.folder, item.outputs.get(fmt), self._taken(item)),
                           folder / Path(item.outputs.get(fmt, {}).get("path", "")).name}:
                if target != folder:
                    with contextlib.suppress(OSError):
                        convert.partial_path(target).unlink(missing_ok=True)

    def _translate(self, item, order, secret):
        """Traduce lo que falta, con el tope del tomo y el de la receta. Devuelve [(clave, traducción o "")] de sus párrafos, o None si se
        paró; lo ya traducido no se pide otra vez."""
        queue = series_queue.open_queue(_queue_name(item.name))
        try:
            with self.lock:
                paths = [i.path for i in self.items if i.name == item.name]
            queue.chain, queue.limits = False, dict(item.recipe["total"])
            queue.arrange(paths)
            volume = next(v for v in queue.volumes if path_key(v.path) == path_key(item.path))
            for other in queue.volumes:
                other.on = other is volume
            volume.limits, volume.state, volume.why, volume.held = dict(item.recipe["limits"]), series_queue.WAITING, "", False
            sections = []

            def load(path, stop):
                data = self.work(stages.to_translate, path, item.recipe, stop=stop)
                if data:
                    sections[:] = data["sections"]
                return data

            if self.stop.is_set():
                return None
            queue.start(order, secret, load)
            while queue.active:
                queue.thread.join(0.2)
                item.why = f"{volume.done} de {volume.total} párrafos" if volume.total else ""
                if self.stop.is_set():
                    queue.pause(cut=self.cut.is_set())
            item.why, item.spent = "", dict(volume.spent)
            if queue.error or volume.state == series_queue.FAILED:
                raise BookError(queue.error or volume.why)
            if volume.state != series_queue.DONE:
                if volume.why:
                    raise BookError(volume.why)
                return None
            if volume.total:
                item.note(f"Traducido: {convert.counted(volume.total, 'párrafo')}")
            with queue._opened(volume) as book, book.lock:
                ids = [k for _, group in book.layout for k in group]
                if not ids:  # al volver a abrirlo aún no sabe el orden de sus párrafos
                    book.place(sections)
                    ids = [k for _, group in book.layout for k in group]
                origins = {book.entries[k].get("engine", "") for k in ids if k in book.entries}
                if notice := publication_notice(origins):
                    item.note("Créditos de la traducción. " + notice)
                return [(key(book.text[k]), (book.entries.get(k) or {}).get("text", "")) for k in ids]
        finally:
            queue.close()
