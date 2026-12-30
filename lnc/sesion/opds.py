"""Catálogo OPDS: las ediciones que la persona elige, para bajarlas desde un lector (KOReader, Thorium, Moon+ Reader…). Solo archivos
terminados: ni revisiones ni proyectos. Por defecto solo contesta a este equipo; en la red local, siempre con usuario y contraseña."""
import base64
import collections
import hashlib
import hmac
import http.server
import json
import logging
import posixpath
import re
import socket
import socketserver
import threading
import time
import urllib.parse
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

from lnc.util import sidefiles

LOG = logging.getLogger("opds")
KINDS = {".epub": "application/epub+zip", ".pdf": "application/pdf", ".mobi": "application/x-mobipocket-ebook",
         ".azw3": "application/vnd.amazon.mobi8-ebook", ".fb2": "application/fb2+xml", ".m4b": "audio/mp4",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
PAGE = 50
PORT = 8765
NAVIGATION = "application/atom+xml;profile=opds-catalog;kind=navigation"
ACQUISITION = "application/atom+xml;profile=opds-catalog;kind=acquisition"
LARGEST_COVER = 20 * 2 ** 20
TRIES, REST = 10, 60  # contraseñas malas seguidas desde una dirección, y segundos sin escucharla


def _path():
    return sidefiles.SETTINGS.parent / "opds.json"


def load():
    """{"files": [ruta], "lan": ¿red local?, "user"}."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    files = data.get("files")
    return {"files": [p for p in files if isinstance(p, str)] if isinstance(files, list) else [], "lan": data.get("lan") is True,
            "user": data["user"] if isinstance(data.get("user"), str) and data["user"] else "lector"}


def save(data):
    _path().parent.mkdir(parents=True, exist_ok=True)
    sidefiles.write_json(_path(), data)


def lan_ip():
    """IP de este equipo en la red local: la de la ruta por defecto. Conectar un socket UDP no envía nada."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def can_share(path):
    return Path(path).suffix.lower() in KINDS


def _text(node):
    return " ".join((node.text or "").split()) if node is not None else ""


def facts(path):
    """Lo que se dice de una edición: {"title", "author", "series", "volume", "lang", "about", "cover": (nombre dentro, tipo)}. De un EPUB,
    lo que él declara; de lo demás, su nombre."""
    path = Path(path)
    out = {"title": path.stem, "author": "", "series": "", "volume": "", "lang": "", "about": "", "cover": None}
    if path.suffix.lower() != ".epub":
        return out
    try:
        with zipfile.ZipFile(path) as z:
            at = re.search(r'full-path="([^"]+)"', z.read("META-INF/container.xml").decode("utf-8", "replace"))[1]
            if z.getinfo(at).file_size > 2 ** 24:
                return out
            root, base = ElementTree.fromstring(z.read(at)), posixpath.dirname(at)
            names = set(z.namelist())
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, zipfile.BadZipFile, ElementTree.ParseError):
        return out
    dc = "{http://purl.org/dc/elements/1.1/}"
    find = lambda tag: _text(next(root.iter(tag), None))  # noqa: E731
    out.update(title=find(f"{dc}title") or out["title"], author=find(f"{dc}creator"), lang=find(f"{dc}language"),
               about=re.sub(r"<[^>]+>", " ", find(f"{dc}description"))[:1000])
    metas = [m for m in root.iter() if m.tag.endswith("}meta")]
    named = {m.get("name") or m.get("property"): m.get("content") or _text(m) for m in metas}
    out["series"] = named.get("belongs-to-collection") or named.get("calibre:series") or ""
    out["volume"] = named.get("group-position") or named.get("calibre:series_index") or ""
    items = {i.get("id"): i for i in root.iter() if i.tag.endswith("}item")}
    cover = next((i for i in items.values() if "cover-image" in (i.get("properties") or "").split()), items.get(named.get("cover")))
    if cover is not None and (cover.get("media-type") or "").startswith("image/"):
        inside = posixpath.normpath(posixpath.join(base, urllib.parse.unquote(cover.get("href") or "")))
        out["cover"] = (inside, cover.get("media-type")) if inside in names else None
    return out


class Catalog:
    """Las ediciones elegidas, por su seña. La seña no dice la ruta, y pedir otra cosa no encuentra nada."""

    def __init__(self, files):
        self.files, self.memo, self.lock = list(files), {}, threading.Lock()

    def books(self):
        """[{seña, ruta, fecha, …facts}] de los archivos que siguen ahí, ordenados por serie, número y título."""
        out = []
        for name in self.files:
            path = Path(name)
            try:
                stat = path.stat()
            except OSError:
                continue
            if not can_share(path) or not path.is_file():
                continue
            key = hashlib.sha256(str(path).encode()).hexdigest()[:20]
            with self.lock:
                old = self.memo.get(key)
            if not old or old[0] != (stat.st_mtime_ns, stat.st_size):
                old = (stat.st_mtime_ns, stat.st_size), facts(path)
                with self.lock:
                    self.memo[key] = old
            out.append(old[1] | {"id": key, "path": path, "at": stat.st_mtime, "size": stat.st_size})
        return sorted(out, key=lambda b: (b["series"].casefold() or b["title"].casefold(), _number(b["volume"]), b["title"].casefold()))

    def find(self, key):
        return next((b for b in self.books() if b["id"] == key), None)


def _number(text):
    try:
        return float(str(text).replace(",", "."))
    except ValueError:
        return 0.0


def _when(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _feed(ident, title, kind, here, body, links=()):
    more = "".join(f'<link rel="{rel}" href={quoteattr(href)} type="{what}"/>' for rel, href, what in links)
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/terms/" '
            f'xmlns:opds="http://opds-spec.org/2010/catalog"><id>urn:lightscriptor:{escape(ident)}</id><title>{escape(title)}</title>'
            f'<updated>{_when(time.time())}</updated><author><name>LightScriptor</name></author>'
            f'<link rel="self" href={quoteattr(here)} type="{kind}"/><link rel="start" href="/opds" type="{NAVIGATION}"/>'
            f'<link rel="search" href="/opds/search.xml" type="application/opensearchdescription+xml"/>{more}{body}</feed>').encode()


def _door(title, href, about, kind=ACQUISITION):
    return (f'<entry><title>{escape(title)}</title><id>urn:lightscriptor:{escape(href)}</id><updated>{_when(time.time())}</updated>'
            f'<content type="text">{escape(about)}</content><link rel="subsection" href={quoteattr(href)} type="{kind}"/></entry>')


def _entry(book):
    series = f"{book['series']}{' · volumen ' + book['volume'] if book['volume'] else ''}" if book["series"] else ""
    name = urllib.parse.quote(book["path"].name)
    cover = "".join(f'<link rel="http://opds-spec.org/image{rel}" href="/opds/cover/{book["id"]}" type={quoteattr(book["cover"][1])}/>'
                    for rel in ("", "/thumbnail")) if book["cover"] else ""
    return (f'<entry><title>{escape(book["title"])}</title><id>urn:lightscriptor:{book["id"]}</id><updated>{_when(book["at"])}</updated>'
            + (f'<author><name>{escape(book["author"])}</name></author>' if book["author"] else "")
            + (f'<dc:language>{escape(book["lang"])}</dc:language>' if book["lang"] else "")
            + (f'<category term={quoteattr(book["series"])} label={quoteattr(series)}/>' if series else "")
            + f'<content type="text">{escape(" — ".join(filter(None, [series, book["about"]])))}</content>{cover}'
            f'<link rel="http://opds-spec.org/acquisition" href="/opds/get/{book["id"]}/{name}" type="{KINDS[book["path"].suffix.lower()]}" '
            f'length="{book["size"]}"/></entry>')


def _list(ident, title, books, address):
    """Una página de libros, con la siguiente y la anterior."""
    base, _, query = address.partition("?")
    asked = dict(urllib.parse.parse_qsl(query))
    page = max(1, int(asked.get("page", "1"))) if asked.get("page", "1").isascii() and asked.get("page", "1").isdigit() else 1
    link = lambda n: f"{base}?{urllib.parse.urlencode(asked | {'page': n})}"  # noqa: E731
    links = [("next", link(page + 1), ACQUISITION)] * (page * PAGE < len(books)) + [("previous", link(page - 1), ACQUISITION)] * (page > 1)
    return _feed(ident, title, ACQUISITION, address, "".join(_entry(b) for b in books[(page - 1) * PAGE:page * PAGE]), links), ACQUISITION


def answer(catalog, address):
    """(datos o ruta, tipo, nombre para guardarlo o "") de una dirección, o None si no hay nada ahí."""
    path, _, query = address.partition("?")
    parts = [urllib.parse.unquote(p) for p in path.strip("/").split("/")]
    if parts[:1] != ["opds"]:
        return None
    match parts[1:]:
        case []:
            body = (_door("Todas las ediciones", "/opds/all", "Por serie y número") + _door("Lo último", "/opds/new", "Lo generado más recientemente")
                    + _door("Series", "/opds/series", "Los libros de cada serie", NAVIGATION) + _door("Autores", "/opds/authors", "Los libros de cada autor",
                                                                                                      NAVIGATION))
            return _feed("inicio", "Biblioteca de LightScriptor", NAVIGATION, "/opds", body), NAVIGATION, ""
        case ["search.xml"]:
            return (b'<?xml version="1.0" encoding="utf-8"?>\n<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">'
                    b"<ShortName>LightScriptor</ShortName><Description>Busca por t\xc3\xadtulo, autor o serie</Description>"
                    b'<Url type="application/atom+xml;profile=opds-catalog;kind=acquisition" template="/opds/search?q={searchTerms}"/>'
                    b"</OpenSearchDescription>", "application/opensearchdescription+xml", "")
        case ["cover", key]:
            book = catalog.find(key)
            if not book or not book["cover"]:
                return None
            try:
                with zipfile.ZipFile(book["path"]) as z:
                    if z.getinfo(book["cover"][0]).file_size <= LARGEST_COVER:
                        return z.read(book["cover"][0]), book["cover"][1], ""
            except (OSError, KeyError, RuntimeError, zipfile.BadZipFile):
                pass
            return None
        case ["get", key, _]:
            book = catalog.find(key)
            return (book["path"], KINDS[book["path"].suffix.lower()], book["path"].name) if book else None
    books = catalog.books()
    match parts[1:]:
        case ["all"]:
            return *_list("todo", "Todas las ediciones", books, address), ""
        case ["new"]:
            return *_list("nuevo", "Lo último", sorted(books, key=lambda b: -b["at"]), address), ""
        case ["search"]:
            words = dict(urllib.parse.parse_qsl(query)).get("q", "").casefold().split()
            hits = [b for b in books if words and all(w in f"{b['title']} {b['author']} {b['series']} {b['volume']}".casefold() for w in words)]
            return *_list("busca", f"Resultados: {len(hits)}", hits, address), ""
        case ["series" | "authors" as field, *name] if len(name) < 2:
            key, title = ("series", "Series") if field == "series" else ("author", "Autores")
            if name:
                return *_list(f"{key}:{name[0]}", name[0], [b for b in books if b[key] == name[0]], address), ""
            count = collections.Counter(b[key] for b in books if b[key])
            doors = "".join(_door(n, f"/opds/{field}/{urllib.parse.quote(n, safe='')}", f"{k} {'libro' if k == 1 else 'libros'}")
                            for n, k in sorted(count.items(), key=lambda i: i[0].casefold()))
            return _feed(key, title, NAVIGATION, path, doors), NAVIGATION, ""
    return None


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        """Sin preguntar al DNS el nombre de este equipo, que sin respuesta dejaba parada la ventana 9 s."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def start(files, host="127.0.0.1", port=PORT, user="", password=""):
    """El servidor, en marcha en un hilo: .port y shutdown(). Fuera de este equipo exige contraseña. Lanza OSError si no puede abrir la
    puerta."""
    if host != "127.0.0.1" and not (user and len(password) >= 8):
        raise ValueError("Para la red local hace falta un usuario y una contraseña de 8 letras o más.")
    catalog = Catalog(files)
    wanted = base64.b64encode(f"{user}:{password}".encode()) if password else b""
    bad = {}  # dirección -> (fallos seguidos, cuándo)

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version, server_version, sys_version, timeout = "HTTP/1.1", "LightScriptor", "", 60

        def allowed(self):
            """200, o por qué no: una web cualquiera no puede preguntar aquí con su nombre (DNS), ni probar claves sin parar."""
            name = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            if name not in {host, "127.0.0.1", "localhost"}:
                return 403
            if not wanted:
                return 200
            who, now = self.client_address[0], time.monotonic()
            times, last = bad.get(who, (0, 0))
            if times >= TRIES and now - last < REST:
                return 429
            given = (self.headers.get("Authorization") or "").encode("latin-1", "replace")
            if given[:6].lower() == b"basic " and hmac.compare_digest(given[6:].strip(), wanted):
                bad.pop(who, None)
                return 200
            if given:
                bad[who] = (1 if times >= TRIES else times + 1, now)
            return 401

        def do_GET(self):
            code = self.allowed()
            if code != 200:
                self.reply(code, b"", "text/plain", {"WWW-Authenticate": 'Basic realm="LightScriptor", charset="UTF-8"'} if code == 401 else {})
                return
            if self.path == "/":
                self.reply(302, b"", "text/plain", {"Location": "/opds"})
                return
            found = answer(catalog, self.path)
            if found is None:
                self.reply(404, b"", "text/plain")
                return
            data, kind, name = found
            more = {"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}"} if name else {}
            if isinstance(data, bytes):
                self.reply(200, data, kind + ("" if kind.startswith("image/") else ";charset=utf-8"), more)
                return
            try:
                with open(data, "rb") as f:
                    self.reply(200, None, kind, more, Path(data).stat().st_size)
                    while self.command == "GET" and (chunk := f.read(1 << 18)):
                        self.wfile.write(chunk)
            except OSError:
                self.close_connection = True

        do_HEAD = do_GET

        def reply(self, code, data, kind, more=(), size=0):
            self.send_response(code)
            for key, value in {"Content-Type": kind, "Content-Length": str(size if data is None else len(data)), "Cache-Control": "no-store",
                               "X-Content-Type-Options": "nosniff", **dict(more)}.items():
                self.send_header(key, value)
            self.end_headers()
            if data and self.command == "GET":
                self.wfile.write(data)

        def log_message(self, form, *args):
            LOG.debug("%s %s", self.client_address[0], form % args)

    server = Server((host, port), Handler)
    server.port, server.catalog = server.server_port, catalog
    threading.Thread(target=server.serve_forever, daemon=True, name="opds").start()
    LOG.info("Catálogo OPDS en %s:%s con %s", host, server.port, len(catalog.files))
    return server
