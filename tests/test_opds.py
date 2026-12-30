"""Catálogo OPDS: lo que se ve, lo que no, y quién puede pedirlo."""
import base64
import http.client
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from lnc.sesion import opds
from tests.helpers import jpeg, visible_window

TMP = None
ATOM = "{http://www.w3.org/2005/Atom}"


def _epub(name, title, series="", number=""):
    path = Path(TMP) / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="OEBPS/c.opf"/></rootfiles></container>')
        z.writestr("OEBPS/c.opf", f'''<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata>
            <dc:title>{escape(title)}</dc:title><dc:creator>Autora &amp; Cía</dc:creator><dc:language>es</dc:language>
            <meta property="belongs-to-collection" id="s">{series}</meta><meta refines="#s" property="group-position">{number}</meta></metadata>
            <manifest><item id="i" href="img/la%20tapa.jpg" media-type="image/jpeg" properties="cover-image"/></manifest></package>''')
        z.writestr("OEBPS/img/la tapa.jpg", jpeg(20, 30))
    return str(path)


def _ask(server, path, method="GET", host=None, **headers):
    link = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    try:
        link.request(method, path, headers={"Host": host or f"127.0.0.1:{server.port}", **headers})
        back = link.getresponse()
        return back.status, back.read(), back.headers
    finally:
        link.close()


def _entries(data):
    return [e.findtext(f"{ATOM}title") for e in ElementTree.fromstring(data).iter(f"{ATOM}entry")]


def test_catalog_lists_searches_and_serves_only_what_was_chosen():
    files = [_epub("dos.epub", "El faro 2", "El faro", "2"), _epub("uno.epub", "El faro 1 <&>", "El faro", "1"), _epub("otro.epub", "Suelto")]
    private = _epub("privado.epub", "Privado")
    review = Path(TMP) / "uno.epub.lnepub.json"
    review.write_text("{}", encoding="utf-8")
    server = opds.start([*files, str(review), str(Path(TMP) / "ya-no-está.epub")], port=0)
    try:
        assert server.server_address[0] == "127.0.0.1"
        assert _entries(_ask(server, "/opds")[1]) == ["Todas las ediciones", "Lo último", "Series", "Autores"]
        code, data, headers = _ask(server, "/opds/all")
        assert code == 200 and "kind=acquisition" in headers["Content-Type"] and _entries(data) == ["El faro 1 <&>", "El faro 2", "Suelto"]
        assert str(TMP).encode() not in data and Path(private).stem.encode() not in data
        assert _entries(_ask(server, "/opds/search?q=faro+c%C3%ADa+2")[1]) == ["El faro 2"]
        assert _entries(_ask(server, "/opds/series")[1]) == ["El faro"]
        assert _entries(_ask(server, "/opds/series/El%20faro")[1]) == ["El faro 1 <&>", "El faro 2"]
        links = {e.get("rel"): e.get("href") for e in ElementTree.fromstring(data).find(f"{ATOM}entry").iter(f"{ATOM}link")}
        code, got, headers = _ask(server, links["http://opds-spec.org/acquisition"])
        assert code == 200 and got == Path(files[1]).read_bytes() and headers["Content-Type"] == "application/epub+zip"
        assert _ask(server, links["http://opds-spec.org/image"])[1] == jpeg(20, 30)
        assert _ask(server, links["http://opds-spec.org/acquisition"], "HEAD")[1] == b""
        for path in ("/uno.epub", "/opds/get/privado/privado.epub", "/opds/get/../../uno.epub.lnepub.json", "/opds/cover/x", "/opds/all/../..", "/x"):
            assert _ask(server, path)[0] == 404, path
        assert _ask(server, "/opds", host="malo.ejemplo")[0] == 403  # una web con el nombre apuntando aquí
        with patch.object(opds, "PAGE", 2):
            first = ElementTree.fromstring(_ask(server, "/opds/all")[1])
            after = next(e.get("href") for e in first.findall(f"{ATOM}link") if e.get("rel") == "next")
            assert _entries(_ask(server, after)[1]) == ["Suelto"]
    finally:
        server.shutdown()
        server.server_close()


def test_local_network_needs_the_password():
    for user, password in (("", ""), ("lector", ""), ("lector", "corta")):
        try:
            opds.start([], host="0.0.0.0", port=0, user=user, password=password).shutdown()
        except ValueError:
            continue
        raise AssertionError((user, password))
    server = opds.start([_epub("red.epub", "En la red")], port=0, user="lector", password="una-larga-ñ")
    good, bad = ({"Authorization": "Basic " + base64.b64encode(f"lector:{p}".encode()).decode()} for p in ("una-larga-ñ", "otra"))
    try:
        code, data, headers = _ask(server, "/opds/all")
        assert code == 401 and not data and headers["WWW-Authenticate"].startswith("Basic")
        assert _ask(server, "/opds/all", **good)[0] == 200
        assert [_ask(server, "/opds/all", **bad)[0] for _ in range(opds.TRIES)] == [401] * opds.TRIES
        assert _ask(server, "/opds/all", **good)[0] == 429  # probar claves sin parar no lleva a nada
        with patch.object(opds, "REST", 0):
            assert _ask(server, "/opds/all", **good)[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_window_shares_the_list_until_it_is_turned_off():
    from lnc.ventana import catalog as window
    root, h = visible_window()
    try:
        parts = window.show(h).parts
        parts["add"]([_epub("ventana.epub", "Desde la ventana"), str(Path(TMP) / "secreto.lncproj")])
        assert list(parts["table"].get_children()) == [str((Path(TMP) / "ventana.epub").resolve())]
        with patch.object(opds, "PORT", 0):
            parts["toggle"]()
        server = window.SERVER
        assert parts["address"].text() == f"http://127.0.0.1:{server.port}/opds" and _entries(_ask(server, "/opds/all")[1]) == ["Desde la ventana"]
        h.catalog_window.close()
        assert _ask(server, "/opds")[0] == 200  # cerrar la ventana no lo apaga
        window.show(h).parts["toggle"]()
        assert window.SERVER is None
    finally:
        window.stop()
        h.close()
