"""La base de datos de la traducción de un libro: un archivo SQLite en los datos de la aplicación, fuera de carpetas que se
sincronizan. Es quien manda mientras se traduce; el .json de junto al libro es su copia (exchange).

Todo lo que se escribe pasa por _writing: una transacción corta, entera o nada, y un OSError en español si no se puede. Nunca
hay una abierta mientras se espera a la red."""
import contextlib
import json
import os
import sqlite3
import threading
import time
import uuid

from lnc.util import sidefiles

SCHEMA = 1
KEEP = 12  # traducciones anteriores que se conservan de cada párrafo
TABLES = """
CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE place (pos INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, text TEXT NOT NULL, chapter TEXT, before TEXT,
                    after TEXT, now TEXT, doubt INTEGER);
CREATE TABLE entry (id TEXT PRIMARY KEY, version INTEGER NOT NULL, data TEXT, base TEXT NOT NULL DEFAULT '',
                    dirty INTEGER NOT NULL DEFAULT 1) WITHOUT ROWID;
CREATE TABLE history (n INTEGER PRIMARY KEY, id TEXT NOT NULL, why TEXT NOT NULL, at REAL NOT NULL, data TEXT NOT NULL);
CREATE INDEX history_id ON history (id);
CREATE TABLE job (id INTEGER PRIMARY KEY, state TEXT NOT NULL, made REAL NOT NULL, ended REAL, request TEXT NOT NULL,
                  limits TEXT, error TEXT);
CREATE TABLE lot (job INTEGER NOT NULL, n INTEGER NOT NULL, chapter TEXT, units TEXT NOT NULL, state TEXT NOT NULL,
                  reason TEXT, remote TEXT, answer TEXT, PRIMARY KEY (job, n)) WITHOUT ROWID;
CREATE INDEX lot_state ON lot (state);
CREATE TABLE attempt (id INTEGER PRIMARY KEY, job INTEGER NOT NULL, lot INTEGER, state TEXT NOT NULL, at REAL NOT NULL,
                      took REAL, held_tokens INTEGER, held_usd REAL, input INTEGER, output INTEGER, usd REAL, known INTEGER,
                      error TEXT);
CREATE INDEX attempt_job ON attempt (job);
CREATE TABLE summary (chapter TEXT, stamp TEXT, text TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (chapter, stamp))
                      WITHOUT ROWID;
"""
# Estados de un lote. «desconocido»: salió y la aplicación se cerró sin saber qué pasó; quizá se cobró
PENDING, SENT, RECEIVED, SAVED, FAILED, CANCELLED, UNKNOWN = ("pendiente", "enviado", "recibido", "guardado", "fallo",
                                                              "cancelado", "desconocido")


REMOTE = "en el servicio"  # estado de un trabajo aplazado (remote): sus lotes los tiene el proveedor


class Newer(Exception):
    """La base la hizo una versión más nueva de la aplicación."""


class Busy(Exception):
    """Otra ventana de la aplicación, en otro proceso, tiene abierta la traducción de este libro."""


class Damaged(OSError):
    """El archivo no es una base de datos, o está roto."""


def _wrong(error):
    """El error de SQLite como OSError, dicho para la persona."""
    return (Damaged if type(error) is sqlite3.DatabaseError else OSError)(_said(error))


def _fault():
    """Punto por el que pasa toda escritura: las pruebas lo cambian para simular un disco lleno."""


def folder():
    return sidefiles.SETTINGS.parent / "traduccion"


def new_id():
    return uuid.uuid4().hex


class _Lock:
    """Candado del sistema sobre un archivo: si la aplicación muere, el sistema lo suelta solo. wait: espera unos segundos a
    que lo suelte otro."""

    def __init__(self, path, wait=False):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except OSError:
            self.file.close()
            raise Busy() from None

    def close(self):
        self.file.close()


@contextlib.contextmanager
def opening():
    """Buscar la base de un libro y, si no hay, crearla: de uno en uno entre aplicaciones. Dos a la vez harían dos bases y
    traducirían (y pagarían) lo mismo."""
    try:
        lock = _Lock(folder() / "abrir.lock", wait=True)
    except OSError:  # sin sitio donde escribir tampoco habrá base (service._open)
        lock = None
    try:
        yield
    finally:
        if lock:
            lock.close()


def _said(error):
    """El error de SQLite, dicho para la persona."""
    text = str(error)
    if "full" in text:
        return "no queda espacio en el disco"
    if "locked" in text:
        return "otro programa la tiene ocupada"
    if "readonly" in text:
        return "no hay permiso para escribir"
    return text


class Store:
    """La base de un libro. path None: en memoria, si no se puede usar el disco; entonces el .json es lo único que queda."""

    def __init__(self, path=None):
        self.path, self.lock, self.guard = path, threading.RLock(), None
        if path:
            self.guard = _Lock(path.with_suffix(".lock"))
        try:
            self.db = sqlite3.connect(path or ":memory:", isolation_level=None, check_same_thread=False, timeout=5)
            if path:
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute("PRAGMA synchronous=FULL")  # con NORMAL, un corte de luz se llevaba lo último pagado
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA:
                raise Newer()
            if version < SCHEMA:
                self._create()
        except sqlite3.Error as error:
            self.close()
            raise _wrong(error) from error
        except BaseException:
            self.close()
            raise

    def _create(self):
        with self._writing() as db:
            for line in TABLES.split(";"):
                if line.strip():
                    db.execute(line)
            db.execute(f"PRAGMA user_version={SCHEMA}")

    def close(self):
        with self.lock:
            if getattr(self, "db", None):
                with contextlib.suppress(sqlite3.Error):
                    self.db.close()
                self.db = None
            if self.guard:
                self.guard.close()
                self.guard = None

    @contextlib.contextmanager
    def _writing(self):
        with self.lock:
            _fault()
            if self.db is None:
                raise OSError("la base de datos ya está cerrada")
            try:
                self.db.execute("BEGIN IMMEDIATE")
                yield self.db
                self.db.execute("COMMIT")
            except BaseException as error:
                with contextlib.suppress(sqlite3.Error):
                    if self.db.in_transaction:
                        self.db.execute("ROLLBACK")
                if isinstance(error, sqlite3.Error):
                    raise _wrong(error) from error
                raise

    def _read(self, sql, args=()):
        with self.lock:
            try:
                return self.db.execute(sql, args).fetchall()
            except sqlite3.Error as error:
                raise _wrong(error) from error
            except AttributeError:
                raise OSError("la base de datos ya está cerrada") from None

    # Datos del libro
    def meta(self):
        return dict(self._read("SELECT name, value FROM meta"))

    def set_meta(self, **values):
        with self._writing() as db:
            self._meta(db, values)

    def _meta(self, db, values):
        db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", [(k, str(v)) for k, v in values.items()])

    def places(self):
        return self._read("SELECT id, text, chapter, before, after, now, doubt FROM place ORDER BY pos")

    def set_places(self, places):
        """places: [(id, text, chapter, before, after, now, doubt)], en el orden del libro."""
        with self._writing() as db:
            db.execute("DELETE FROM place")
            db.executemany("INSERT INTO place VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [(n, *p) for n, p in enumerate(places)])

    def entries(self):
        """({id: traducción}, {id: versión}). Una borrada conserva su versión: una respuesta tardía no la resucita."""
        done, versions = {}, {}
        for k, version, data in self._read("SELECT id, version, data FROM entry"):
            versions[k] = version
            if data is not None:
                done[k] = json.loads(data)
        return done, versions

    def history(self):
        """{id: [{"text", …, "why", "at"}]}, de la más nueva a la más vieja."""
        out = {}
        for k, why, at, data in self._read("SELECT id, why, at, data FROM history ORDER BY n DESC"):
            out.setdefault(k, []).append(json.loads(data) | {"why": why, "at": at})
        return out

    def _entries(self, db, changed, versions, late):
        db.executemany("INSERT INTO entry (id, version, data) VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET "
                       "version = excluded.version, data = excluded.data, dirty = 1",
                       [(k, versions[k], None if v is None else json.dumps(v, ensure_ascii=False)) for k, v in changed.items()])
        now = time.time()
        db.executemany("INSERT INTO history (id, why, at, data) VALUES (?, ?, ?, ?)",
                       [(k, v["why"], v.get("at") or now, json.dumps({a: b for a, b in v.items() if a not in ("why", "at")},
                                                                     ensure_ascii=False)) for k, v in late])
        for k in {k for k, _ in late}:
            db.execute("UPDATE entry SET dirty = 1 WHERE id = ?", (k,))  # también va en el .json: que un corte no lo olvide
            db.execute("DELETE FROM history WHERE id = ? AND n NOT IN (SELECT n FROM history WHERE id = ? ORDER BY n DESC "
                       "LIMIT ?)", (k, k, KEEP))

    def write(self, changed, versions, late=(), **meta):
        """Traducciones cambiadas ({id: traducción, o None si se borró}) y las que pasan al historial ([(id, …)])."""
        with self._writing() as db:
            self._entries(db, changed, versions, late)
            self._meta(db, meta)

    def exported(self):
        """({id: huella de lo último que se copió al .json}, {id con cambios que aún no están en él})."""
        rows = self._read("SELECT id, base, dirty FROM entry")
        return {k: base for k, base, _ in rows}, {k for k, _, dirty in rows if dirty}

    def set_exported(self, prints, versions, **meta):
        """El .json ya tiene estas traducciones (prints: {id: huella}). Una que cambió mientras se escribía sigue pendiente."""
        with self._writing() as db:
            db.executemany("UPDATE entry SET base = ?, dirty = (version != ?) WHERE id = ?",
                           [(prints[k], versions[k], k) for k in prints])
            self._meta(db, meta)

    def drop_history(self, k):
        with self._writing() as db:
            db.execute("DELETE FROM history WHERE id = ?", (k,))

    # Trabajos
    def add_job(self, request, limits, lots):
        """El trabajo con todos sus lotes, de una vez. lots: [(capítulo, [[id, versión esperada]…])]. Devuelve su número."""
        with self._writing() as db:
            job = db.execute("INSERT INTO job (state, made, request, limits) VALUES ('activo', ?, ?, ?)",
                             (time.time(), json.dumps(request, ensure_ascii=False), json.dumps(limits))).lastrowid
            db.executemany("INSERT INTO lot (job, n, chapter, units, state) VALUES (?, ?, ?, ?, ?)",
                           [(job, n, chapter, json.dumps(units), PENDING) for n, (chapter, units) in enumerate(lots)])
        return job

    def handing_over(self, job, costs):
        """Apunta, antes de entregarlos al servicio de una vez, todos los lotes. costs: [(tokens, usd)] de lo más que puede
        costar cada uno. Desde ya cuentan como «los tiene el servicio» (away): entregarlos tarda, y otra ventana los pediría."""
        now = time.time()
        with self._writing() as db:
            db.execute("UPDATE job SET state = ? WHERE id = ?", (REMOTE, job))
            db.execute("UPDATE lot SET state = ? WHERE job = ?", (SENT, job))
            db.executemany("INSERT INTO attempt (job, lot, state, at, held_tokens, held_usd) VALUES (?, ?, 'enviado', ?, ?, ?)",
                           [(job, n, now, tokens, usd) for n, (tokens, usd) in enumerate(costs)])

    def handed_over(self, job, remote):
        """El servicio ya los tiene, con ese id: a partir de aquí se pueden recoger aunque la aplicación se cierre."""
        with self._writing() as db:
            db.execute("UPDATE lot SET remote = ? WHERE job = ?", (remote, job))

    def refs(self, job):
        """{lote: número de su envío sin respuesta}."""
        return dict(self._read("SELECT lot, MAX(id) FROM attempt WHERE job = ? AND state = 'enviado' GROUP BY lot", (job,)))

    def away(self):
        """{id} de los párrafos que tiene ahora el servicio en un envío aplazado: pedirlos otra vez sería pagarlos dos veces."""
        return {k for units, in self._read("SELECT units FROM lot JOIN job ON job.id = lot.job WHERE job.state = ? AND lot.state = ?",
                                           (REMOTE, SENT)) for k, *_ in json.loads(units)}

    def end_job(self, job, state, error=""):
        with self._writing() as db:
            db.execute("UPDATE job SET state = ?, ended = ?, error = ? WHERE id = ?", (state, time.time(), error, job))
            if state == "cancelado":  # lo que ya salió no se sabe cómo acabó; lo demás no saldrá
                db.execute("UPDATE lot SET state = ? WHERE job = ? AND state = ?", (UNKNOWN, job, SENT))
                db.execute("UPDATE lot SET state = ? WHERE job = ? AND state = ?", (CANCELLED, job, PENDING))

    def sending(self, job, lot, info):
        """Apunta un envío antes de hacerlo. Devuelve su número."""
        with self._writing() as db:
            db.execute("UPDATE lot SET state = ? WHERE job = ? AND n = ? AND state != ?", (SENT, job, lot, RECEIVED))
            return db.execute("INSERT INTO attempt (job, lot, state, at, held_tokens, held_usd) VALUES (?, ?, 'enviado', ?, ?, ?)",
                              (job, lot, time.time(), info["tokens"], info["usd"])).lastrowid

    def _answered(self, db, answers):
        now = time.time()
        for info in answers:
            state = "respondido" if info["ok"] else "rechazado" if info["free"] else "incierto"
            db.execute("UPDATE attempt SET state = ?, took = ? - at, input = ?, output = ?, usd = ?, known = ?, error = ? "
                       "WHERE id = ?", (state, now, info["input"], info["output"], info["usd"], info["known"],
                                        info["error"], info["ref"]))

    def received(self, job, lot, texts, answers):
        """La respuesta de un lote que aún se va a repasar: tras un corte se aprovecha sin volver a pedirla."""
        with self._writing() as db:
            self._answered(db, answers)
            db.execute("UPDATE lot SET state = ?, answer = ? WHERE job = ? AND n = ?",
                       (RECEIVED, json.dumps(texts, ensure_ascii=False), job, lot))

    def finish(self, job, lot, state, reason, answers, changed=None, versions=None, late=()):
        """El lote acabó: su resultado, su consumo y su estado, en la misma transacción. La respuesta cruda ya no hace falta."""
        with self._writing() as db:
            self._answered(db, answers)
            if changed or late:
                self._entries(db, changed or {}, versions, late)
            db.execute("UPDATE lot SET state = ?, reason = ?, answer = NULL WHERE job = ? AND n = ?", (state, reason, job, lot))

    def answered(self, answers):
        with self._writing() as db:
            self._answered(db, answers)

    def spent(self, job):
        """{"requests", "tokens", "usd"} de un trabajo. De un envío sin respuesta cuenta lo que se había reservado."""
        row = self._read("SELECT COUNT(*), SUM(CASE state WHEN 'respondido' THEN input + output WHEN 'rechazado' THEN 0 "
                         "ELSE held_tokens END), SUM(CASE state WHEN 'respondido' THEN usd WHEN 'rechazado' THEN 0 "
                         "ELSE held_usd END) FROM attempt WHERE job = ?", (job,))[0]
        return {"requests": row[0], "tokens": row[1] or 0, "usd": row[2] or 0.0}

    def jobs(self, limit=50):
        """Los últimos trabajos, del más nuevo al más viejo, con sus lotes por estado y su consumo. Sin claves: el pedido
        nunca las lleva."""
        out = []
        for job, state, made, ended, request, limits, error in self._read(
                "SELECT id, state, made, ended, request, limits, error FROM job ORDER BY id DESC LIMIT ?", (limit,)):
            lots = dict(self._read("SELECT state, COUNT(*) FROM lot WHERE job = ? GROUP BY state", (job,)))
            out.append({"id": job, "state": state, "made": made, "ended": ended, "request": json.loads(request),
                        "limits": json.loads(limits or "null") or {}, "error": error or "", "lots": lots, "spent": self.spent(job)})
        return out

    def lots(self, job, *states):
        """[{"n", "chapter", "units", "state", "reason", "remote", "answer"}] de ese trabajo en esos estados (o todos)."""
        rows = self._read("SELECT n, chapter, units, state, reason, remote, answer FROM lot WHERE job = ? ORDER BY n", (job,))
        return [{"n": n, "chapter": chapter, "units": json.loads(units), "state": state, "reason": reason or "",
                 "remote": remote or "", "answer": json.loads(answer) if answer else None}
                for n, chapter, units, state, reason, remote, answer in rows if not states or state in states]

    def progress(self, job):
        """{capítulo: {estado: párrafos}} de ese trabajo, en el orden en que se piden."""
        out = {}
        for chapter, state, many in self._read("SELECT chapter, state, SUM(json_array_length(units)) FROM lot WHERE job = ? "
                                               "GROUP BY chapter, state ORDER BY MIN(n)", (job,)):
            out.setdefault(chapter, {})[state] = many
        return out

    def interrupted(self):
        """[(trabajo, lo que se pidió)] de los que quedaron a medias porque la aplicación se cerró de golpe. También un envío
        aplazado del que no se llegó a saber el id: no se puede recoger."""
        return [(job, json.loads(request)) for job, request in
                self._read("SELECT id, request FROM job WHERE state = 'activo' OR state = ? AND NOT EXISTS "
                           "(SELECT 1 FROM lot WHERE lot.job = job.id AND lot.remote != '') ORDER BY id", (REMOTE,))]

    def lose(self, job):
        """Tras un corte: lo enviado sin respuesta queda «desconocido»."""
        with self._writing() as db:
            db.execute("UPDATE lot SET state = ? WHERE job = ? AND state = ?", (UNKNOWN, job, SENT))
            db.execute("UPDATE attempt SET state = 'incierto' WHERE job = ? AND state = 'enviado'", (job,))

    def forget_unknown(self, ids):
        """Los lotes de resultado desconocido con alguno de esos párrafos ya se van a repetir: dejan de avisar."""
        with self._writing() as db:
            for job, n, units in db.execute("SELECT job, n, units FROM lot WHERE state = ?", (UNKNOWN,)).fetchall():
                if any(k in ids for k, *_ in json.loads(units)):
                    db.execute("UPDATE lot SET state = ? WHERE job = ? AND n = ?", (CANCELLED, job, n))

    def unknown(self):
        """{id} de los párrafos que se enviaron sin que conste su respuesta."""
        return {k for units, in self._read("SELECT units FROM lot WHERE state = ?", (UNKNOWN,)) for k, *_ in json.loads(units)}

    # Resúmenes
    def summary(self, chapter, stamp):
        found = self._read("SELECT text FROM summary WHERE chapter = ? AND stamp = ?", (chapter, stamp))
        return found[0][0] if found else ""

    def keep_summary(self, chapter, stamp, text):
        """Guarda el resumen; los de otra versión del capítulo ya no valen."""
        with self._writing() as db:
            db.execute("DELETE FROM summary WHERE chapter = ?", (chapter,))
            db.execute("INSERT INTO summary VALUES (?, ?, ?, ?)", (chapter, stamp, text, time.time()))


def path_of(book_id):
    return folder() / f"{book_id}.sqlite"


def peek(path):
    """Lo que dice de sí una base sin abrirla para escribir: {"id", "path", "at", "stamp", "ids"}, o None si no se puede leer.
    ids: los párrafos que tienen traducción."""
    try:
        with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            meta = dict(db.execute("SELECT name, value FROM meta").fetchall())
            ids = {k for k, in db.execute("SELECT id FROM entry WHERE data IS NOT NULL")}
        return {"id": path.stem, "path": meta.get("path", ""), "at": path.stat().st_mtime, "stamp": meta.get("stamp", ""), "ids": ids}
    except (sqlite3.Error, OSError):
        return None


def find_by_path(where):
    """Las bases que dicen ser de ese archivo, la más reciente primero (peek). Para no perder una traducción cuyo .json
    desapareció o lo escribió una versión anterior."""
    found = [peek(path) for path in folder().glob("*.sqlite")] if folder().is_dir() else []
    return sorted((base for base in found if base and base["path"] == str(where)), key=lambda base: -base["at"])


def set_aside(path):
    """Aparta una base dañada, con su diario: pegado a otra base, la estropearía."""
    copy = sidefiles.backup(path)
    for end in ("", "-wal", "-shm"):
        with contextlib.suppress(FileNotFoundError):
            os.replace(f"{path}{end}", f"{copy}{end}")
    return copy
