"""El puente de Flutter (lnc/puente): protocolo, órdenes y el proceso real."""
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

TMP = None
ROOT = Path(__file__).resolve().parent.parent


def test_channel_sends_one_utf8_line_per_message_from_many_threads():
    from lnc.puente.channel import Channel

    out = io.BytesIO()
    channel = Channel(io.BytesIO(b'{"a": 1}\n\n  \n{"b": "canci\xc3\xb3n"}\n'), out)
    assert list(channel.requests()) == [b'{"a": 1}\n', b'{"b": "canci\xc3\xb3n"}\n']
    threads = [threading.Thread(target=channel.send, args=({"id": k, "texto": "ñandú " * 500},)) for k in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    lines = out.getvalue().split(b"\n")
    assert lines[-1] == b"" and len(lines) == 21
    assert sorted(json.loads(line)["id"] for line in lines[:-1]) == list(range(20))
    assert "ñandú".encode() in lines[0]


def test_channel_keeps_stdout_for_the_protocol():
    """print del motor y escrituras de C en el descriptor 1 van a stderr; el protocolo sale limpio."""
    code = ("import os; from lnc.puente.channel import open_std; channel = open_std(); print('ruido');"
            "os.write(1, b'ruido de C\\n'); channel.send({'id': 1, 'texto': 'canción'})")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout == '{"id": 1, "texto": "canción"}\n'.encode(), result.stdout
    assert b"ruido" in result.stderr and b"ruido de C" in result.stderr


def test_job_runs_in_a_worker_process_with_progress():
    from lnc.puente.jobs import Job
    from lnc.sesion.conversion import _analyze
    from tests.helpers import make_novel

    seen = []
    book = Job(_analyze, (str(make_novel()),), progress=lambda done, total: seen.append((done, total))).run()[0]
    assert book.blocks and seen and seen[-1][0] <= seen[-1][1]


def test_job_reports_book_errors_in_spanish():
    from lnc.puente.jobs import Job, WorkError
    from lnc.sesion.conversion import _analyze

    broken = TMP / "roto.pdf"
    broken.write_bytes(b"esto no es un PDF")
    try:
        Job(_analyze, (str(broken),)).run()
    except WorkError as e:
        assert str(e) and "Traceback" not in str(e)
    else:
        raise AssertionError("Un PDF roto no da error")


def test_job_cancel_kills_the_worker():
    import time

    from lnc.puente.jobs import Cancelled, Job

    job = Job(time.sleep, (60,))
    threading.Timer(2.0, job.cancel).start()
    started = time.perf_counter()
    try:
        job.run()
    except Cancelled:
        pass
    else:
        raise AssertionError("El trabajo cancelado terminó")
    assert time.perf_counter() - started < 20
    job.proc.join(10)
    assert not job.proc.is_alive()


def test_job_cancelled_before_starting_leaves_no_worker():
    import time

    from lnc.puente.jobs import Cancelled, Job

    job = Job(time.sleep, (60,))
    job.cancel()
    try:
        job.run()
    except Cancelled:
        pass
    else:
        raise AssertionError("El trabajo cancelado terminó")
    job.proc.join(10)
    assert not job.proc.is_alive()


class _Bridge:
    """El puente en un hilo de la prueba: request() manda y devuelve la respuesta de ese id; los eventos quedan
    en events."""

    def __init__(self):
        from lnc.puente.channel import Channel
        from lnc.puente.server import Bridge
        from lnc.util import sidefiles

        self._old_settings = sidefiles.SETTINGS
        sidefiles.SETTINGS = TMP / "puente" / "ajustes.json"
        sidefiles.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        to_bridge, self.inp = os.pipe()
        self.out, from_bridge = os.pipe()
        self.writer = os.fdopen(self.inp, "wb")
        self.reader = os.fdopen(self.out, "rb")
        self._bridge_inp = os.fdopen(to_bridge, "rb")
        self._bridge_out = os.fdopen(from_bridge, "wb")
        self.bridge = Bridge(Channel(self._bridge_inp, self._bridge_out))
        self.thread = threading.Thread(target=self.bridge.serve, daemon=True)
        self.thread.start()
        self._queue = queue.Queue()
        self._reader_thread = threading.Thread(target=self._pump, daemon=True)
        self._reader_thread.start()
        self.replies, self.events, self.next = {}, [], 0

    def _pump(self):
        try:
            for line in self.reader:
                if line.strip():
                    self._queue.put(json.loads(line))
        finally:
            self._queue.put(None)  # fin de la tubería

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def send(self, cmd, raw=None, **args):
        self.next += 1
        line = raw if raw is not None else json.dumps({"id": self.next, "cmd": cmd, "args": args}).encode()
        self.writer.write(line + b"\n")
        self.writer.flush()
        return self.next

    def wait(self, rid, timeout=60):
        deadline = time.monotonic() + timeout
        while rid not in self.replies:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"Sin respuesta para la petición {rid!r} en {timeout} s")
            try:
                message = self._queue.get(timeout=remaining)
            except queue.Empty:
                raise AssertionError(f"Sin respuesta para la petición {rid!r} en {timeout} s") from None
            if message is None:
                raise AssertionError(f"El puente cerró stdout antes de responder a {rid!r}")
            if "evento" in message:
                self.events.append(message)
            else:
                self.replies[message["id"]] = message
        return self.replies.pop(rid)

    def request(self, cmd, **args):
        return self.wait(self.send(cmd, **args))

    def close(self):
        from lnc.util import sidefiles

        try:
            self.writer.close()
            self.thread.join(30)
            assert not self.thread.is_alive()
        finally:
            for stream in (self._bridge_out, self._bridge_inp):
                try:
                    stream.close()
                except OSError:
                    pass
            self._reader_thread.join(10)
            try:
                self.reader.close()
            except OSError:
                pass
            sidefiles.SETTINGS = self._old_settings
        assert not self._reader_thread.is_alive()


def _novel():
    from tests.helpers import make_novel

    pdf = make_novel()
    for old in pdf.parent.glob("*.lnepub.json*"):
        old.unlink()
    return pdf


def test_bridge_opens_changes_rows_and_saves():
    from lnc.sesion.review import _review_path
    from lnc.sesion.rows import CUT, ON

    pdf = _novel()
    with _Bridge() as bridge:
        opened = bridge.request("abrir", ruta=str(pdf))
        assert opened["ok"], opened
        result = opened["result"]
        assert result["paginas"] > 0 and result["filas"] and result["movida"] is False
        assert result["salida"].endswith(".epub")
        assert any(e["evento"] == "progreso" for e in bridge.events)
        # Fila de título (no ilustración: Session.rename rechaza ilustraciones)
        head = next(r["item"] for r in result["filas"] if r["kind"] == ON and r["page"])
        changed = bridge.request("fila", item=head, tipo=CUT)["result"]["filas"]
        assert any(r["item"] == head and r["kind"] == CUT for r in changed)
        assert bridge.request("deshacer")["result"]["filas"]
        assert bridge.request("fila", item=head, atajo="q")["ok"]
        assert bridge.request("renombrar", item=head, titulo="Nuevo título")["ok"]
        data = bridge.request("datos", campos={"title": "Mi libro", "font": "Fuente Inexistente"})["result"]
        assert data["datos"]["title"] == "Mi libro" and any("Fuente Inexistente" in a for a in data["avisos"])
        assert bridge.request("guardar")["ok"]
        saved = json.loads(_review_path(pdf).read_text(encoding="utf-8"))
        assert saved["rows"][head][:2] == [CUT, "Nuevo título"] and saved["title"] == "Mi libro"


def test_bridge_answers_out_of_order_and_generates():
    from lnc.motor import convert

    pdf = _novel()
    with _Bridge() as bridge:
        opening = bridge.send("abrir", ruta=str(pdf))
        early = bridge.request("pagina", n=1, ancho=200)  # sin libro aún: responde antes que abrir
        assert not early["ok"] and early["error"] == "No hay ningún libro abierto."
        assert bridge.wait(opening)["ok"]
        page = bridge.request("pagina", n=1, ancho=200)["result"]["png"]
        assert page.startswith("iVBOR")  # PNG en base64
        assert bridge.request("pagina", n=999, ancho=200)["error"] == "Esa página no existe."
        out = TMP / "puente.epub"
        generated = bridge.request("generar", salida=str(out))
        assert generated["ok"], generated
        assert Path(generated["result"]["ruta"]) == out and out.is_file()
        assert generated["result"]["problemas"] == convert.check_epub(out)


def test_bridge_answers_bad_requests_and_keeps_going():
    with _Bridge() as bridge:
        bridge.send("", raw=b"esto no es json")
        bridge.send("", raw=b'{"id": 50, "args": {}}')
        bridge.send("", raw=b'{"id": 51, "cmd": "abrir", "args": "roto"}')
        bad = [bridge.wait(None), bridge.wait(50), bridge.wait(51)]
        assert all(not r["ok"] and r["error"] for r in bad), bad
        assert bridge.request("volar")["error"] == "Orden desconocida: volar."
        assert bridge.request("abrir")["error"] == "Falta el argumento «ruta»."
        missing = bridge.request("abrir", ruta=str(TMP / "no-existe.pdf"))["error"]
        assert missing.startswith("No se encuentra el archivo")
        assert bridge.request("opciones")["ok"]


def test_bridge_orders_without_book():
    with _Bridge() as bridge:
        for cmd, args in (("fila", {"item": "1"}), ("renombrar", {"item": "1", "titulo": "x"}), ("deshacer", {}),
                          ("datos", {"campos": {}}), ("guardar", {}), ("generar", {}), ("pagina", {"n": 1})):
            reply = bridge.request(cmd, **args)
            assert reply["error"] == "No hay ningún libro abierto.", (cmd, reply)


def test_bridge_one_job_at_a_time_and_cancel():
    from lnc.motor import convert

    pdf = _novel()
    with _Bridge() as bridge:
        opening = bridge.send("abrir", ruta=str(pdf))
        second = bridge.request("abrir", ruta=str(pdf))
        assert second["error"] == "Espera a que termine el trabajo en curso.", second
        assert bridge.wait(opening)["ok"]
        out = TMP / "cancelado.epub"
        generating = bridge.send("generar", salida=str(out))
        assert bridge.request("cancelar", id=generating)["result"]["cancelado"] in (True, False)
        reply = bridge.wait(generating)
        assert reply["ok"] or reply["error"] == "Cancelado."
        assert not Path(convert.partial_path(out)).exists()


def test_bridge_refuses_a_book_open_in_the_classic_app():
    from lnc.sesion.lock import BookLock

    pdf = _novel()
    with _Bridge() as bridge:
        other = BookLock(pdf)  # la app clásica lo tiene abierto
        assert other.acquire()
        try:
            assert bridge.request("abrir", ruta=str(pdf))["error"] == "El libro está abierto en LightScriptor clásico."
        finally:
            other.release()
        assert bridge.request("abrir", ruta=str(pdf))["ok"]
        assert bridge.request("clasica")["result"]["comando"]
        reopened = BookLock(pdf)
        assert reopened.acquire()  # «clasica» soltó el libro
        reopened.release()


def test_bridge_recents_and_options():
    from lnc.util.row_colors import KINDS

    pdf = _novel()
    with _Bridge() as bridge:
        assert bridge.request("abrir", ruta=str(pdf))["ok"]
        books = bridge.request("recientes")["result"]["libros"]
        assert books[0]["ruta"] == str(pdf.resolve()) and books[0]["nombre"] == pdf.name
        options = bridge.request("opciones")["result"]
        assert options["colores"]["claro"] == KINDS[False] and options["atajos"]["c"]


def test_bridge_clasica_waits_for_running_job():
    from lnc.puente.server import _PendingJob

    pdf = _novel()
    with _Bridge() as bridge:
        assert bridge.request("abrir", ruta=str(pdf))["ok"]
        with bridge.bridge.jobs_lock:
            bridge.bridge.jobs[999] = _PendingJob()
        try:
            reply = bridge.request("clasica")
            assert not reply["ok"] and reply["error"] == "Espera a que termine el trabajo en curso.", reply
        finally:
            with bridge.bridge.jobs_lock:
                bridge.bridge.jobs.pop(999, None)


def test_bridge_clasica_keeps_lock_when_save_fails():
    from lnc.sesion.lock import BookLock
    from lnc.sesion.review import _review_path

    pdf = _novel()
    with _Bridge() as bridge:
        assert bridge.request("abrir", ruta=str(pdf))["ok"]
        review = _review_path(pdf)
        review.mkdir()  # en su sitio, una carpeta: session.save() falla con OSError
        try:
            reply = bridge.request("clasica")
            assert not reply["ok"] and reply["error"], reply
            other = BookLock(pdf)
            assert not other.acquire()  # el libro sigue abierto y con candado
            other.release()
        finally:
            review.rmdir()


def test_pending_job_cancel_forwards_to_assigned_job():
    from lnc.puente.server import _PendingJob

    class _FakeJob:
        def __init__(self):
            self.cancelled = False

        def cancel(self):
            self.cancelled = True

    pending, fake = _PendingJob(), _FakeJob()
    pending.job = fake
    pending.cancel()
    assert pending.cancelled and fake.cancelled


def test_bridge_rejects_surrogates_and_deep_json_and_keeps_going():
    from lnc.puente.channel import Channel

    out = io.BytesIO()
    Channel(io.BytesIO(), out).send({"id": 1, "texto": "\ud800"})
    assert json.loads(out.getvalue().decode("utf-8")) == {"id": 1, "texto": "?"}

    with _Bridge() as bridge:
        bridge.send("", raw=b'{"id": 52, "cmd": "renombrar", "args": {"item": "1", "titulo": "\\ud800"}}')
        bridge.send("", raw=b'{"id": "\\ud800", "cmd": "opciones", "args": {}}')
        bridge.send("", raw=b"[" * 2000 + b"]" * 2000)
        bad = [bridge.wait(52), bridge.wait("?"), bridge.wait(None)]
        assert all(not r["ok"] and r["error"] == "Petición mal formada." for r in bad), bad
        assert bridge.request("opciones")["ok"]


def test_bridge_opens_with_null_recent_and_bool_recent_max():
    from lnc.util import sidefiles

    pdf = _novel()
    other = TMP / "otro.pdf"
    other.write_bytes(b"%PDF-1.4\n")
    with _Bridge() as bridge:
        sidefiles.SETTINGS.write_text(json.dumps({"recent": None, "recent_max": True}), encoding="utf-8")
        assert bridge.request("abrir", ruta=str(pdf))["ok"]
        books = bridge.request("recientes")["result"]["libros"]
        assert books and books[0]["ruta"] == str(pdf.resolve())
        # recent_max=True (bool) no vale 1 y no recorta la lista de recientes
        sidefiles.SETTINGS.write_text(json.dumps({"recent": [str(other)], "recent_max": True}), encoding="utf-8")
        assert bridge.request("abrir", ruta=str(pdf))["ok"]
        saved = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))
        assert saved["recent"] == [str(pdf.resolve()), str(other)]


def _process(*args):
    """El puente como lo lanza Flutter: las tres tuberías, stderr vaciado en un hilo, ajustes en TMP."""
    env = {**os.environ, "APPDATA": str(TMP / "appdata")}
    proc = subprocess.Popen([sys.executable, "main.py", "--puente", *args], cwd=ROOT, env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    threading.Thread(target=proc.stderr.read, daemon=True).start()  # si no, la tubería se llena y Python se para
    return proc


def _call(proc, rid, cmd, **args):
    proc.stdin.write(json.dumps({"id": rid, "cmd": cmd, "args": args}).encode() + b"\n")
    proc.stdin.flush()
    while True:
        box = []
        reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
        reader.start()
        reader.join(60)
        assert box, f"El puente no respondió a {cmd} en 60 s"
        line = box[0]
        assert line, f"El puente se cerró sin responder a {cmd}"
        message = json.loads(line)
        if message.get("id") == rid and "evento" not in message:
            return message


def test_bridge_process_ends_on_stdin_close_and_saves():
    from lnc.sesion.review import _review_path
    from lnc.sesion.rows import CUT

    pdf = _novel()
    proc = _process()
    try:
        opened = _call(proc, 1, "abrir", ruta=str(pdf))
        assert opened["ok"], opened
        head = next(r["item"] for r in opened["result"]["filas"] if r["kind"] != CUT and r["page"])
        assert _call(proc, 2, "fila", item=head, tipo=CUT)["ok"]
        proc.stdin.close()  # Flutter se cierra antes del autoguardado
        assert proc.wait(60) == 0
        assert proc.stdout.read() == b""
    finally:
        if proc.poll() is None:
            proc.kill()
    saved = json.loads(_review_path(pdf).read_text(encoding="utf-8"))
    assert saved["rows"][head][0] == CUT


def test_bridge_process_without_pipes_exits():
    env = {**os.environ, "APPDATA": str(TMP / "appdata")}
    code = ("import sys, runpy; sys.stdin = None; sys.argv = ['main.py', '--puente'];"
            "runpy.run_path('main.py', run_name='__main__')")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, timeout=60)
    assert result.returncode == 2 and result.stdout == b"", result


def test_job_cancel_ends_the_worker_even_if_taskkill_fails():
    import time

    from lnc.puente import jobs

    old, jobs._kill_tree = jobs._kill_tree, lambda pid: None  # taskkill falla o vence su plazo
    try:
        job = jobs.Job(time.sleep, (60,))
        threading.Timer(2.0, job.cancel).start()
        try:
            job.run()
        except jobs.Cancelled:
            pass
        else:
            raise AssertionError("El trabajo cancelado terminó")
        assert not job.proc.is_alive()
    finally:
        jobs._kill_tree = old


def test_bridge_keeps_the_open_book_when_the_next_is_locked():
    from lnc.sesion.lock import BookLock
    from lnc.sesion.rows import CUT, ON

    first = _novel()
    second = TMP / "segundo.pdf"
    second.write_bytes(first.read_bytes())
    with _Bridge() as bridge:
        opened = bridge.request("abrir", ruta=str(first))["result"]
        head = next(r["item"] for r in opened["filas"] if r["kind"] == ON and r["page"])
        other = BookLock(second)  # la app clásica tiene abierto el segundo
        assert other.acquire()
        try:
            reply = bridge.request("abrir", ruta=str(second))
            assert reply["error"] == "El libro está abierto en LightScriptor clásico.", reply
        finally:
            other.release()
        assert bridge.request("fila", item=head, tipo=CUT)["ok"]  # el primero sigue abierto
        mine = BookLock(first)
        assert not mine.acquire()  # y con su candado
        mine.release()


def test_bridge_answers_short_orders_in_order_and_no_cancel_after_finish():
    from lnc.puente.server import _PendingJob
    from lnc.sesion.rows import ON

    pdf = _novel()
    with _Bridge() as bridge:
        rows = bridge.request("abrir", ruta=str(pdf))["result"]["filas"]
        head = next(r["item"] for r in rows if r["kind"] == ON and r["page"])
        click = bridge.send("fila", item=head)
        undo = bridge.send("deshacer")  # sin esperar a la fila: debe revertirla
        assert bridge.wait(click)["result"]["filas"]
        reverted = bridge.wait(undo)["result"]["filas"]
        assert any(r["item"] == head and r["kind"] == ON for r in reverted), reverted
        done = _PendingJob()
        done.finished = True
        with bridge.bridge.jobs_lock:
            bridge.bridge.jobs[998] = done
        try:
            assert bridge.request("cancelar", id=998)["result"]["cancelado"] is False
            assert not done.cancelled
        finally:
            with bridge.bridge.jobs_lock:
                bridge.bridge.jobs.pop(998, None)


def test_bridge_opens_with_a_lone_surrogate_in_settings():
    from lnc.util import sidefiles

    pdf = _novel()
    with _Bridge() as bridge:
        sidefiles.SETTINGS.write_text('{"recent": ["\\ud800"]}', encoding="utf-8")
        reply = bridge.request("abrir", ruta=str(pdf))
        assert reply["ok"], reply
        assert bridge.request("fila", item=next(iter(r["item"] for r in reply["result"]["filas"])))["ok"]
