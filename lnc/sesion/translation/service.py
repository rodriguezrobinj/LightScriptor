"""La traducción abierta de un libro, sin ventana. Hay una sola por libro aunque la miren dos ventanas: guarda cada párrafo,
decide si una respuesta llega tarde y lleva los trabajos (jobs).

entries es lo que vale y lo cambia cualquier hilo, siempre bajo lock. Cada ventana tiene su View, con una copia que solo cambia
ella al llamar a sync: así una respuesta que llega no se confunde con algo que se escribió a mano."""
import collections
import contextlib
import operator
import threading
import time
from pathlib import Path

from lnc.motor.translate import Chapter, Place, Unit, align, flat, key, short_line
from lnc.util import sidefiles
from lnc.util.system import disk_reason

from . import exchange, store
from .exchange import fingerprint, path

DELAY = 20  # segundos entre un cambio y su copia al .json: cada copia escribe el libro entero
ROW = operator.attrgetter("id", "text", "chapter", "before", "after", "now", "doubt")
LATE, BEFORE, OTHER, SOURCE, TWIN = "llegó tarde", "anterior", "otra copia", "del original anterior", "en otro sitio del libro"

_OPEN, _OPEN_LOCK = {}, threading.RLock()


def _where(pdf):
    return str(path(pdf).resolve())


def open_book(pdf, classic=False):
    """La Translation de ese libro, la misma si ya está abierta; cada quien la suelta con close. classic: el modo anterior, que
    guarda solo en el .json. Lanza OSError si el archivo no se puede leer, store.Busy si lo tiene otra aplicación, y
    store.Newer o exchange.NewerFile si lo hizo una versión más nueva."""
    with _OPEN_LOCK:
        found = _OPEN.get(_where(pdf))
        if found is None:
            if classic:  # lo último que se tradujo puede estar solo en la base
                with contextlib.suppress(store.Newer):
                    Translation(pdf).drop(save=True)
            found = _OPEN[_where(pdf)] = Translation(pdf, classic)
        found.users += 1
        return found


def flush(pdf):
    """Si la traducción de ese libro está abierta, lleva al .json lo que aún no está en él."""
    with _OPEN_LOCK:
        found = _OPEN.get(_where(pdf))
    if found is not None:
        found.export()


def close_all():
    """Al salir de la aplicación: deja los .json al día y suelta las bases."""
    with _OPEN_LOCK:
        for found in list(_OPEN.values()):
            found.drop(save=True)


class View:
    """Lo que ve una ventana. done: {id: traducción}, su copia; news: ids que cambiaron desde el último sync; held: el párrafo
    que se está escribiendo en ella: lo que llegue para él queda de alternativa."""

    def __init__(self, book):
        self.book, self.news, self.held = book, set(), None
        with book.lock:
            self.done = dict(book.entries)
            book.views.append(self)

    def sync(self):
        """Pone done al día. Devuelve los ids que cambiaron."""
        with self.book.lock:
            ids, self.news = self.news, set()
            for k in ids:
                if k in self.book.entries:
                    self.done[k] = self.book.entries[k]
                else:
                    self.done.pop(k, None)
            return ids


class Translation:
    def __init__(self, pdf, classic=False):
        self.pdf, self.path, self.users, self.lock, self.views = pdf, path(pdf), 0, threading.RLock(), []
        self.src, self.dst = "auto", "es"
        self.layout, self.jobs = [], []  # layout: [(título, [id])] de los tramos del libro
        self.text = {}  # id -> original
        self.trouble = self.copy_trouble = self.backup = ""  # lo que no se pudo guardar en la base; en el .json; copia apartada
        self.notices = []  # lo que pasó al abrir, para decirlo
        self.unsaved, self.waiting = set(), {"late": [], "lots": []}  # lo que aún no está en la base
        self.copying, self.timer, self.closed = threading.Lock(), None, False
        with contextlib.nullcontext() if classic else store.opening():
            self._open(classic)
        self._recover()
        self._schedule()

    # Abrir
    def _open(self, classic):
        data = None
        try:
            data = exchange.parse(self.path)
        except FileNotFoundError:
            pass
        except exchange.DAMAGED:
            self.backup = exchange.set_aside(self.path).name
        self.store, self.direct = None, classic  # sin base: el .json es lo único, y se escribe cada vez
        meta, self.id = {}, data["book"] if data else ""
        if not classic:
            try:
                meta = self._find_store(data)
            except OSError as e:
                self.direct = True
                self.notices.append(f"No se pudo usar la base de datos local ({e}): la traducción se guarda solo junto al libro.")
        if self.direct:
            self.store, self.id = store.Store(), self.id or store.new_id()
            self._load()
        self.stamp = meta.get("stamp", "")
        self.src, self.dst = (data or meta).get("src") or self.src, (data or meta).get("dst") or self.dst
        self.fields = (self.src, self.dst)
        if data and self._stamp() != self.stamp:
            self._absorb(data)
        with contextlib.suppress(OSError):  # si no se puede escribir, se dirá al guardar algo de verdad
            self.store.set_meta(path=self.path.resolve(), src=self.src, dst=self.dst, stamp=self.stamp)

    def _load(self):
        self.entries, self.version = self.store.entries()
        self.base, self.unexported = self.store.exported()
        self.alternatives = self.store.history()
        self.places = [exchange.as_place(row) for row in self.store.places()]

    def _find_store(self, data):
        """Abre la base del libro y devuelve sus datos. Un archivo copiado a otro sitio es otro libro, con su propia base: si
        no, las dos copias se pisarían. Uno movido sigue siendo el mismo."""
        here = str(self.path.resolve())
        if not self.id:
            for found in store.find_by_path(here):
                # Dañado o aún sin copiar: vale la base. Sin su número pero con los mismos párrafos: lo reescribió una versión
                # anterior de la aplicación. Si no, es un .json borrado a propósito, o de otro libro: se ofrece (older)
                if (self.backup or not found["stamp"]) if data is None else 2 * len(found["ids"] & {*data["done"]}) > len(data["done"]):
                    self.id = found["id"]
                    break
        found = store.peek(store.path_of(self.id)) if self.id else None
        if found and found["path"] not in ("", here):
            before = Path(found["path"])
            if before.exists() or not before.parent.is_dir():
                self.id = ""
        self.id = self.id or store.new_id()
        try:
            self.store = store.Store(store.path_of(self.id))
            self._load()
        except store.Damaged:
            if self.store:
                self.store.close()
            store.set_aside(store.path_of(self.id))
            self.store = store.Store(store.path_of(self.id))
            self._load()
            self.notices.append("La base de datos local estaba dañada: se rehízo con la copia de junto al libro.")
        return self.store.meta()

    def _stamp(self):
        try:
            found = self.path.stat()
        except OSError:
            return ""
        return f"{found.st_mtime_ns}-{found.st_size}"

    def _absorb(self, data):
        """Junta un .json cambiado desde fuera (una versión anterior de la aplicación, otro equipo, una copia repuesta) con lo de
        aquí: gana lo que cambió desde la última copia; si cambiaron los dos, lo escrito a mano, y lo otro queda de
        alternativa."""
        self.stamp = self._stamp()
        theirs, changed, late = exchange.spread(data, self.places), {}, []
        for k in {*theirs, *self.entries}:
            mine, new, base = self.entries.get(k), theirs.get(k), self.base.get(k, "")
            print_mine, print_new = fingerprint(mine), fingerprint(new)
            if print_new in (print_mine, base) or (new is None and data["version"] < 2):
                continue  # igual, o solo cambió lo de aquí; y un archivo de antes no sabe contar las repeticiones
            if print_mine == base:
                changed[k] = new
                if mine:
                    late.append((k, mine | {"why": OTHER}))
            elif new is not None:
                if new["hand"] and not (mine and mine["hand"]):
                    changed[k], new = new, mine
                if new:
                    late.append((k, new | {"why": OTHER}))
        # Una repetición que se dejó sin traducir a propósito: que no la rellene la de otra
        changed |= {k: None for k, v in data["places"].items() if v is None and k not in self.version}
        for k, found in data["alternatives"].items():
            have = {v["text"] for v in self.alternatives.get(k, ())}
            late += [(k, v) for v in reversed(found) if v["text"] not in have]
        if changed or late:
            with contextlib.suppress(OSError):
                self._commit(changed, late)

    def _recover(self):
        """Lo que quedó a medias al cerrarse la aplicación de golpe: una respuesta ya recibida se guarda sin pedirla otra
        vez; un envío sin respuesta queda apuntado, porque quizá se cobró."""
        saved = 0
        with contextlib.suppress(OSError):
            for job, request in self.store.interrupted():
                self.store.lose(job)
                for lot in self.store.lots(job, store.RECEIVED):
                    expected = dict(lot["units"])
                    answer = {k: self._entry(k, text, request) for k, text in (lot["answer"] or {}).items()}
                    changed = {k: v for k, v in answer.items() if self.version.get(k, 0) == expected.get(k)}
                    late = [(k, v | {"why": LATE}) for k, v in answer.items() if k not in changed]
                    self._commit(changed, late, (job, lot["n"], store.SAVED, "", ()))
                    saved += len(changed)
                self.store.end_job(job, "interrumpido")
        if saved:
            self.notices.append(f"Se recuperaron {saved} párrafos que habían llegado antes de cerrarse la aplicación.")

    def _entry(self, k, text, request):
        source = self.text.get(k) or next((p.text for p in self.places if p.id == k), "")
        return {"text": text, "hand": False, "src": request.get("src", self.src), "dst": request.get("dst", self.dst),
                "source": source, **({"engine": request["engine"]} if request.get("engine") else {})}

    # Los párrafos del libro
    def place(self, sections):
        """Da su id a cada párrafo del libro de hoy. sections: [(título, [texto])]. Devuelve las apariciones, en orden. Una
        nueva de un texto ya traducido hereda su traducción si todas dicen lo mismo; si no, queda como alternativa."""
        with self.lock:
            fresh, before = not self.places, {p.id: p for p in self.places}
            # Un .json de antes: su original dice qué párrafo era, aunque el libro ya tenga puesta la traducción
            old = self.places or [Place(k, v["source"]) for k, v in self.entries.items() if key(v.get("source") or "") == k]
            found = align(old, [(text, title) for title, texts in sections for text in texts],
                          {k: v["text"] for k, v in self.entries.items()}, ordered=not fresh)
            by_key = collections.defaultdict(dict)
            for p in [*self.places, *found]:
                if p.id in self.entries:
                    by_key[key(p.text)][p.id] = self.entries[p.id]
            changed, late = {}, []
            for p in found:
                entry, old = self.entries.get(p.id), before.get(p.id)
                twins = {v["text"]: v for v in by_key.get(key(p.text), {}).values()}
                if entry and old and old.text != p.text:  # el original se corrigió: aquella traducción ya no vale
                    changed[p.id] = None
                    late.append((p.id, entry | {"why": SOURCE}))
                elif entry and old and old.now not in ("", p.now) and p.now and flat(entry["text"]) != flat(p.now):
                    # se corrigió en el libro, ya traducido: vale lo escrito allí, y volver a aplicar no lo deshace
                    changed[p.id] = {k: v for k, v in entry.items() if k != "review"} | {"text": p.now, "hand": True}
                    late.append((p.id, entry | {"why": BEFORE}))
                elif not entry and not old and p.id not in self.version:
                    if len(twins) == 1 and (fresh or not short_line(p.text)):
                        changed[p.id] = dict(*twins.values())
                    else:
                        late += [(p.id, v | {"why": TWIN}) for v in twins.values()]
                elif entry and (not old and not fresh or p.doubt and not (old and old.doubt)):
                    # Vuelve una frase que se quitó, o no se sabe cuál de las repetidas es: las de las otras, a mano
                    have = {entry["text"], *(v["text"] for v in self.alternatives.get(p.id, ()))}
                    late += [(p.id, v | {"why": TWIN}) for text, v in twins.items() if text not in have]
            moved, self.places, self.text = found != self.places, found, {p.id: p.text for p in found}
            self.layout, start = [], 0
            for title, texts in sections:
                self.layout.append((title, [p.id for p in found[start:start + len(texts)]]))
                start += len(texts)
            with contextlib.suppress(OSError):
                if moved:
                    self.store.set_places([ROW(p) for p in found])
                if changed or late:
                    self._commit(changed, late)
            return found

    def chapters(self, wanted, dst, near=5, repeats=True, review=False, include_context=False):
        """[Chapter] con los párrafos de wanted (ids). repeats: un texto corto repetido se pide una vez para todos; los largos,
        siempre."""
        with self.lock:
            layout, texts, entries = self.layout, self.text, dict(self.entries)
        wanted, first, twins = set(wanted), {}, collections.defaultdict(list)
        for k in [k for _, ids in layout for k in ids if k in wanted] if not review else ():
            if repeats or not short_line(texts[k]):
                if first.setdefault(texts[k], k) != k:
                    twins[first[texts[k]]].append(k)
        taken = {k for group in twins.values() for k in group}
        said = {k: v["text"] for k, v in entries.items() if v.get("dst", dst) == dst}
        out, before = [], []
        for n, (title, ids) in enumerate(layout):
            units = tuple(Unit(k, texts[k], tuple(twins.get(k, ())), entries[k]["text"] if review else "")
                          for k in ids if k in wanted and k not in taken and (k in entries or not review))
            if units or include_context:
                out.append(Chapter(str(n), title, units, tuple((k, texts[k]) for k in ids), tuple(before[-near:]),
                                   {k: said[k] for k in ids if k in said and (review or k not in wanted)}))
            before += [(texts[k], said[k]) for k in ids if k in said and k not in wanted][-near:]
        return out

    # Guardar
    def _commit(self, changed, late=(), lot=None):
        """Pone traducciones nuevas (None: borrada) en memoria y en la base. Si la base falla, lo dice con OSError y queda
        apuntado para retry: de memoria no se pierde nada."""
        with self.lock:
            for k, entry in changed.items():
                self.version[k] = self.version.get(k, 0) + 1
                if entry is None:
                    self.entries.pop(k, None)
                else:
                    self.entries[k] = entry
            late = [(k, v if v.get("at") else v | {"at": time.time()}) for k, v in late]
            for k, v in late:
                self.alternatives[k] = [v, *self.alternatives.get(k, ())][:store.KEEP]
            for view in self.views:
                view.news |= changed.keys()
            self.unsaved |= changed.keys()
            self.unexported |= changed.keys() | {k for k, _ in late}
            self.waiting["late"] += late
            if lot:
                self.waiting["lots"].append(lot)
            self._write()

    def _write(self):
        """Lleva a la base todo lo que falta. Con un solo lote, todo en su transacción: o consta entero o se repite."""
        with self.lock:
            changed, late, lots = {k: self.entries.get(k) for k in self.unsaved}, self.waiting["late"], self.waiting["lots"]
            try:
                if len(lots) == 1:
                    self.store.finish(*lots[0], changed, self.version, late)
                else:
                    if changed or late:
                        self.store.write(changed, self.version, late)
                    for lot in lots:
                        self.store.finish(*lot)
                if self.direct:
                    self._copy()
            except OSError as e:
                self.trouble = disk_reason(e)
                raise
            self.unsaved, self.waiting, self.trouble = set(), {"late": [], "lots": []}, ""
            self._schedule()

    def put(self, changed, why=BEFORE, late=()):
        """Cambios hechos en la ventana: {id: traducción, o None si se borró}. Lo que había queda como alternativa, salvo con
        why=None. Falso si no se pudo guardar (trouble dice por qué): sigue en memoria."""
        with self.lock:
            late = [*late, *((k, self.entries[k] | {"why": why}) for k, new in changed.items() if why
                             and k in self.entries and (new is None or new["text"] != self.entries[k]["text"]))]
            with contextlib.suppress(OSError):
                self._commit(changed, late)
            return not self.trouble

    def retry(self):
        """Guarda lo que no se pudo, en la base y junto al libro. Cierto si ya no falta nada."""
        with contextlib.suppress(OSError):
            self._write()
            return self.export()
        return False

    def languages(self, src, dst):
        """Los idiomas elegidos en la ventana, para el .json."""
        if (src, dst) != (self.src, self.dst):
            self.src, self.dst = src, dst
            self._schedule()

    def forget(self, k):
        """Quita las alternativas de un párrafo."""
        with self.lock, contextlib.suppress(OSError):
            self.alternatives.pop(k, None)
            self.unexported.add(k)
            self.store.drop_history(k)
            self._schedule()

    def deliver(self, job, lot, texts, problems, answers):
        """Un lote terminado. Cada traducción se pone si su párrafo sigue como cuando se pidió; si alguien lo cambió, lo borró o
        lo está escribiendo, queda de alternativa. Devuelve (ids puestos, ids que llegaron tarde)."""
        with self.lock:
            changed, late, held = {}, [], {view.held for view in self.views}
            for unit in lot.units:
                for k in (unit.id, *unit.twins) if texts.get(unit.id) else ():
                    entry, old = self._entry(k, texts[unit.id], vars(job.order)), self.entries.get(k)
                    if (self.version.get(k, 0) != job.expected.get(k) or k in held
                            or self.text.get(k, unit.text) != unit.text):
                        late.append((k, entry | {"why": LATE}))
                        continue
                    if old and old["text"] != entry["text"]:
                        late.append((k, old | {"why": BEFORE}))
                    changed[k] = entry
            state = store.SAVED if len(problems) < len(lot.units) else store.FAILED
            missed = {k for k, v in late if v["why"] == LATE}
            self._commit(changed, late, (job.id, lot.id, state, next(iter(problems.values()), ""), answers))
            return set(changed), missed

    def judge(self, found, answers=(), lot=None):
        """Lo que dijo la IA revisora: {id: (traducción que miró, resultado)}. Solo cuenta si la traducción sigue siendo esa;
        lo corregido a mano no se toca. Devuelve los ids apuntados."""
        with self.lock:
            changed, held = {}, {view.held for view in self.views}
            for k, (text, result) in found.items():
                entry = self.entries.get(k)
                if result is not False and entry and not entry["hand"] and entry["text"] == text and k not in held:
                    changed[k] = entry | {"review": {"for": key(text)} | (result or {"ok": True})}
            self._commit(changed, (), lot and (*lot, answers))
            return set(changed)

    # La copia junto al libro
    def _pending(self):
        return bool(self.unexported) or self.fields != (self.src, self.dst)

    def _schedule(self):
        if self._pending() and not self.timer and not self.closed:
            self.timer = threading.Timer(DELAY, self._timed)
            self.timer.daemon = True
            self.timer.start()

    def _timed(self):
        started = time.monotonic()
        self.export()
        # Un libro enorme en un disco lento: que copiarlo no sea lo único que hace
        time.sleep(min(60, 10 * (time.monotonic() - started)))
        with self.lock:
            self.timer = None
            self._schedule()  # si OneDrive lo tenía abierto, otra vez dentro de un rato

    def export(self):
        """Pone el .json al día. Cierto si lo está. Lo guardado en la base no depende de esto."""
        with self.copying, self.lock if self.direct else contextlib.nullcontext():
            if (self.unsaved or self.waiting["lots"]) and not self.direct and not self.closed:
                with contextlib.suppress(OSError):
                    self._write()
            if not self.closed and self._pending():
                try:
                    self._copy()
                    self.copy_trouble = ""
                except exchange.NewerFile:
                    self.copy_trouble = "lo escribió una versión más nueva de la aplicación"
                except OSError as e:
                    self.copy_trouble = disk_reason(e)
            return not self.copy_trouble

    def _copy(self):
        if self.path.exists() and self.stamp != self._stamp():  # alguien lo cambió desde la última copia
            try:
                data = exchange.parse(self.path)
            except exchange.DAMAGED:
                exchange.set_aside(self.path)
            else:
                with self.lock:
                    self._absorb(data)
        with self.lock:
            ids, fields, entries = set(self.unexported), (self.src, self.dst), dict(self.entries)
            versions = {k: self.version[k] for k in ids if k in self.version}
            places, alternatives = list(self.places), dict(self.alternatives)
        prints = {k: fingerprint(entries.get(k)) for k in versions}
        text = exchange.lines(self.id, *fields, entries, places, alternatives)
        store._fault()
        sidefiles.write_text(self.path, text)
        with self.lock:
            self.stamp, self.fields = self._stamp(), fields
            self.base |= prints
            self.unexported -= {k for k in ids if k not in versions or self.version[k] == versions[k]}
            if self.unsaved:  # la base no tiene lo que ya está en el archivo: al abrir hay que volver a leerlo
                return
            with contextlib.suppress(OSError):  # peor caso: la próxima vez se compara el archivo entero
                self.store.set_exported(prints, versions, stamp=self.stamp, src=fields[0], dst=fields[1], path=self.path.resolve())

    def save_copy(self, where):
        """Copia de recuperación en otro archivo, con todo lo que hay en memoria. Lanza OSError."""
        with self.lock:
            text = "".join(exchange.lines(self.id, self.src, self.dst, self.entries, self.places, self.alternatives))
        sidefiles.write_text(Path(where), (text,))

    def older(self):
        """Otras bases de este mismo archivo con traducciones (store.find_by_path): su .json se borró o se cambió por otro."""
        return [] if self.direct else [found for found in store.find_by_path(self.path.resolve())
                                       if found["id"] != self.id and found["ids"] - self.entries.keys()]

    def bring_back(self, source):
        """Recupera lo de otra base (su id) o de una copia (.json): lo que aquí falta se pone y lo que aquí es distinto queda de
        alternativa. Devuelve cuántos párrafos puso. Lanza OSError o exchange.DAMAGED."""
        if isinstance(source, Path):
            entries = exchange.spread(exchange.parse(source), self.places)
        else:
            with contextlib.closing(store.Store(store.path_of(source))) as other:
                entries = other.entries()[0]
        with self.lock:
            changed = {k: v for k, v in entries.items() if k not in self.entries}
            late = [(k, v | {"why": OTHER}) for k, v in entries.items()
                    if k in self.entries and v["text"] != self.entries[k]["text"]]
            with contextlib.suppress(OSError):
                self._commit(changed, late)
        return len(changed)

    # Trabajos (jobs.py los ejecuta)
    def unfinished(self):
        """El último trabajo de traducir que quedó a medias y sus párrafos sin traducir: (trabajo, [id]), o None."""
        last = next((job for job in self.store.jobs(5) if job["request"].get("mode") == "translate"), None)
        if self.jobs or not last or last["state"] not in ("pausado", "interrumpido", "fallido", "parcial"):
            return None
        # Lo que llegó tarde (se estaba escribiendo ese párrafo) ya está en sus alternativas: no se paga otra vez
        came = {k for k, found in self.alternatives.items() if any(v["why"] == LATE and v["at"] >= last["made"] for v in found)}
        ids = [k for lot in self.store.lots(last["id"]) if lot["state"] != store.CANCELLED
               for k, version, *_ in lot["units"] if self.version.get(k, 0) == version and k in self.text and k not in came]
        return (last, ids) if ids else None

    def close(self, view=None, force=False):
        """Una ventana ya no la necesita. La última deja el .json al día y suelta la base. Falso si algo no se pudo guardar:
        entonces sigue abierta, salvo con force."""
        with _OPEN_LOCK:
            if self.users <= 1 and self.trouble and not force and not self.retry():
                return False
            if view in self.views:
                self.views.remove(view)
            self.users -= 1
            if self.users <= 0:
                self.drop(save=True)
            return True

    def drop(self, save=False):
        """Suelta el libro. save: con el .json al día, si se puede."""
        with _OPEN_LOCK:
            if save:
                self.export()
            if self.timer:
                self.timer.cancel()
            with self.copying:
                self.closed = True
                self.store.close()
            if _OPEN.get(_where(self.pdf)) is self:
                del _OPEN[_where(self.pdf)]
