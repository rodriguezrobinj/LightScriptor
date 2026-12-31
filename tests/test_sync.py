"""Sincronización WebDAV con un servidor temporal de verdad en 127.0.0.1 y dos equipos (dos carpetas de datos)."""
import base64
import contextlib
import hashlib
import http.server
import json
import os
import shutil
import threading
import uuid
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

from lnc.sesion import backups, projects, sync, webdav
from lnc.util import credentials, sidefiles
from tests.helpers import visible_window, wait_for

TMP = None
USER, PASSWORD = "lectora", "clave-de-prueba-1"


class Dav(http.server.BaseHTTPRequestHandler):
    """WebDAV mínimo en memoria: server.files {ruta: datos}, server.folders; server.fault cambia cómo se porta."""
    protocol_version = "HTTP/1.1"

    def handle_one_request(self):
        with contextlib.suppress(ConnectionError):
            super().handle_one_request()

    def say(self, code, data=b"", **headers):
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def answer(self):
        s, path = self.server, self.path.strip("/")
        size = int(self.headers.get("Content-Length") or 0)
        if s.fault == "corta" and self.command == "PUT" and path.endswith(".lncproj"):
            self.rfile.read(min(size, 10))
            self.connection.close()
            self.close_connection = True
            return
        body = self.rfile.read(size)
        s.asked.append((self.command, path))
        if s.fault == "caído":
            return self.say(503)
        if self.headers.get("Authorization") != "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode():
            return self.say(401)
        parent = path.rpartition("/")[0]
        tag = lambda: f'"{hashlib.sha1(s.files[path]).hexdigest()}"'  # noqa: E731
        if self.command == "MKCOL":
            code = 405 if path in s.folders else 201 if parent in s.folders else 409
            s.folders.add(path)
            return self.say(code)
        if self.command == "PUT":
            if s.before_put:
                s.before_put(path)
            if parent not in s.folders:
                return self.say(409)
            if s.fault != "sin condiciones" and (self.headers.get("If-None-Match") == "*" and path in s.files or self.headers.get("If-Match") and (
                    path not in s.files or self.headers["If-Match"] != tag())):
                return self.say(412)
            s.files[path] = body
            return self.say(201)
        if self.command == "PROPFIND":
            if path not in s.folders:
                return self.say(404)
            inside = [p for p in (*s.folders, *s.files) if p.rpartition("/")[0] == path and p]
            nodes = "".join(f"<d:response><d:href>/{escape(p)}</d:href><d:propstat><d:prop><d:resourcetype>{'<d:collection/>' * (p in s.folders)}"
                            f"</d:resourcetype></d:prop></d:propstat></d:response>" for p in [path, *inside])
            return self.say(207, f'<d:multistatus xmlns:d="DAV:">{nodes}</d:multistatus>'.encode())
        if path not in s.files:
            return self.say(404)
        if self.command == "DELETE":
            del s.files[path]
            return self.say(204)
        return self.say(200, s.files[path], ETag=tag())

    do_GET = do_PUT = do_DELETE = do_MKCOL = do_PROPFIND = answer

    def log_message(self, *args):
        pass


@contextlib.contextmanager
def server():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Dav)
    s.daemon_threads = True
    s.files, s.folders, s.fault, s.before_put, s.asked = {}, {"", "dav"}, "", None, []
    s.url = f"http://127.0.0.1:{s.server_port}/dav"
    threading.Thread(target=s.serve_forever, daemon=True).start()
    vault = {}
    with (patch.object(credentials, "put", lambda n, u, p: vault.__setitem__(n, p)), patch.object(credentials, "get", lambda n: vault.get(n, "")),
          patch.object(credentials, "forget", lambda n: vault.pop(n, None))):
        s.vault = vault
        try:
            yield s
        finally:
            s.shutdown()
            s.server_close()


@contextlib.contextmanager
def device(name):
    """Los datos de un equipo."""
    home = Path(TMP) / name / "datos"
    with patch.object(sidefiles, "SETTINGS", home / "ajustes.json"), patch.object(sidefiles, "data_dir", lambda: home):
        yield


def _book(name):
    book = Path(TMP) / name / "Novela.txt"
    book.parent.mkdir(parents=True, exist_ok=True)
    book.write_text("Hola a todos.", encoding="utf-8")
    return book


def _write(book, title):
    sidefiles.write_json(projects.review_path(book), {"title": title, "rows": {}, "source_id": projects.identity(book)})


def _title(book):
    return json.loads(projects.review_path(book).read_text(encoding="utf-8"))["title"]


def test_two_diverged_copies_never_overwrite_each_other():
    a, b = _book("a1"), _book("b1")
    with server() as s:
        with device("a1"):
            _write(a, "de A")
            sync.connect(s.url, USER, PASSWORD)
            key = sync.track(a, "Novela")
            assert sync.sync(key) == sync.SENT and sync.sync(key) == sync.SAME
            assert PASSWORD not in "".join(p.read_text(encoding="utf-8") for p in sidefiles.data_dir().rglob("*.json"))
        with device("b1"):  # el segundo equipo ya tenía otra cosa: es un conflicto, no se sube ni se baja nada
            _write(b, "de B")
            sync.connect(s.url, USER, PASSWORD)
            assert sync.track(b) == key and sync.sync(key) == sync.CONFLICT and _title(b) == "de B"
            copy = Path(TMP) / "bajado.lncproj"
            version = sync.download(key, copy)
            sync.adopt(b, version, copy)
            assert _title(b) == "de A" and sync.sync(key) == sync.SAME
            assert backups.listing(b)[0]["title"] == "de B"  # lo que había aquí se puede recuperar
            _write(b, "de B, seguido")
            assert sync.sync(key) == sync.SENT
        with device("a1"):
            assert sync.sync(key) == sync.NEWER and _title(a) == "de A"  # se avisa; bajarla lo decide la persona
            _write(a, "de A, seguido")
            assert sync.sync(key) == sync.CONFLICT
            assert sync.sync(key, keep_here=True) == sync.SENT
            kept = sync.versions(key)
            assert len(kept) == 3, kept  # la de B sigue en el servidor
            _write(a, "de A, final")

            def meanwhile(path):  # B escribe justo entre que A mira y A sube
                if path.endswith("actual.json"):
                    s.before_put = None
                    s.files[path] = json.dumps(json.loads(s.files[path]) | {"version": f"20261229-000000-{'b' * 12}.lncproj", "mark": "de B"}).encode()
            s.before_put = meanwhile
            assert sync.sync(key) == sync.CONFLICT
            assert json.loads(s.files[next(p for p in s.files if p.endswith("actual.json"))])["mark"] == "de B"


def test_offline_queue_interrupted_upload_and_disconnect():
    book = _book("c1")
    with server() as s, device("c1"):
        _write(book, "uno")
        sync.connect(s.url, USER, PASSWORD, original=True)
        key = sync.track(book, "Novela")
        assert sync.due() == [key] and sync.sync(key) == sync.SENT and not sync.due()
        first = dict(s.files)
        _write(book, "dos")
        assert sync.touch(book) == key
        for fault in ("caído", "corta"):
            s.fault = fault
            assert sync.sync(key) == sync.WAITING, fault
            assert s.files == first and _title(book) == "dos"  # una subida cortada no cambia lo que vale
        waiting = sync.books()[key]
        assert waiting["tries"] == 2 and not sync.due() and sync.due(waiting["next"] + 1) == [key]
        s.fault = ""
        assert sync.sync(key) == sync.SENT and sync.books()[key]["state"] == sync.SENT
        # Un equipo nuevo, sin el libro: sale de la nube con su original
        with device("c2"):
            sync.connect(s.url, USER, PASSWORD)
            assert [(k, f["title"], f["original"]) for k, f in sync.remote_books()] == [(key, "Novela", True)]
            copy = Path(TMP) / "nuevo.lncproj"
            version = sync.download(key, copy)
            other = projects.unpack(copy, TMP)
            sync.adopt(other, version)
            assert _title(other) == "dos" and sync.sync(key) == sync.SAME
        # Volver a una versión anterior la sube como nueva: nada se pierde
        old = next(v.name for v in sync.versions(key) if any(p.endswith(v.name) for p in first))
        sync.download(key, copy, old)
        sync.adopt(book, sync.books()[key]["version"], copy, old=True)
        assert _title(book) == "uno" and sync.sync(key) == sync.SENT and len(sync.versions(key)) == 3
        stored = dict(s.files)
        sync.disconnect()
        assert sync.account() is None and not sync.books() and not s.vault and s.files == stored and _title(book) == "uno"


def test_account_is_refused_when_it_would_not_be_safe():
    with server() as s, device("d1"):
        for url in ("http://nube.ejemplo.org/dav", "nube.ejemplo.org", "https://yo:clave@nube.ejemplo.org/", "file:///c:/"):
            try:
                webdav.check_url(url)
            except ValueError:
                continue
            raise AssertionError(url)
        for user, fault in (("otra", ""), (USER, "sin condiciones")):
            s.fault = fault
            try:
                sync.connect(s.url, user, PASSWORD)
            except webdav.DavError:
                assert sync.account() is None and not s.vault and not s.files
            else:
                raise AssertionError(fault)


def test_system_vault_keeps_and_forgets_a_password():
    if not (shutil.which("secret-tool") or __import__("os").name == "nt"):
        return
    name = f"prueba-{uuid.uuid4()}"
    try:
        credentials.put(name, "yo", "cláve • larga")
        assert credentials.get(name) == "cláve • larga"
    finally:
        credentials.forget(name)
    assert credentials.get(name) == ""


def test_window_connects_uploads_and_brings_the_other_version():
    from lnc.qt.qtk import messagebox
    from lnc.ventana import sync as window
    home = Path(TMP) / "ventana-datos"
    book = _book("w1")
    with server() as s, patch.dict(os.environ, APPDATA=str(home)), patch.object(messagebox, "askyesno", return_value=True) as asked, \
            patch.object(messagebox, "showerror") as failed:
        root, h = visible_window(home / sidefiles.APP_NAME / "ajustes.json")
        try:
            h.open_path(str(book))
            wait_for(lambda: h.book is not None and not h.done)
            view = window.show(h).view
            view.url.setText(s.url)
            view.user.setText(USER)
            view.password.setText("mala")
            view.connect()
            wait_for(lambda: not view.busy)
            assert failed.call_count == 1 and view.form.isVisibleTo(view.win) and not view.panel.isVisibleTo(view.win)
            view.password.setText(PASSWORD)
            view.connect()
            wait_for(lambda: not view.busy)
            assert view.panel.isVisibleTo(view.win) and not view.password.text()
            view.add()
            key = view.picked()
            wait_for(lambda: not view.busy)
            assert view.mine.set(key, "state") == "Al día" and s.files
            h.title_var.set("Desde la ventana")
            h.save_review()
            window.leave(h)  # al dejar el libro sube solo
            wait_for(lambda: not window.running())
            other = _book("w2")
            with device("w2"):
                sync.connect(s.url, USER, PASSWORD)
                copy = Path(TMP) / "w2.lncproj"
                sync.track(other)
                version = sync.download(key, copy)
                sync.adopt(other, version, copy)
                assert _title(other) == "Desde la ventana"
                state = json.loads(projects.review_path(other).read_text(encoding="utf-8"))
                sidefiles.write_json(projects.review_path(other), state | {"title": "Desde el otro equipo"})
                assert sync.sync(key) == sync.SENT
            asked.reset_mock()
            h.open_path(str(book))
            wait_for(lambda: h.title_var.get() == "Desde el otro equipo", 60)
            assert any("otro equipo" in c.args[1] for c in asked.call_args_list), (sync.books().get(key), h.status.text(), bool(h.done))
            wait_for(lambda: not h.done and not window.running())
            view.disconnect()
            assert view.form.isVisibleTo(view.win) and not s.vault
        finally:
            h.close()
