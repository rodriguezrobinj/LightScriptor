"""Lo justo de WebDAV para sincronizar (Nextcloud, ownCloud, un NAS…): mirar, bajar, subir con condición y borrar. No sigue
redirecciones, y fuera de la red de casa solo habla por HTTPS: la contraseña va en cada petición."""
import base64
import http.client
import ipaddress
import os
import re
import ssl
import time
import urllib.parse
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree

from lnc.motor.convert.storage import partial_path

SECONDS = 30
LARGEST_LISTING = 16 * 2 ** 20
CHUNK = 1 << 18


class DavError(OSError):
    """El servidor contestó algo que no sirve. code: el de HTTP, 0 si no llegó a contestar."""

    def __init__(self, text, code=0):
        super().__init__(text)
        self.code = code


class Offline(DavError):
    """Sin red, o el servidor no puede ahora: se vuelve a intentar más tarde."""


class Changed(DavError):
    """El archivo ya no es el que se vio: otro equipo escribió antes."""


@dataclass
class Item:
    name: str
    folder: bool
    size: int
    at: float


def is_local(host):
    """¿Está en este equipo o en la red de casa?"""
    try:
        found = ipaddress.ip_address(host)
        return found.is_private or found.is_loopback
    except ValueError:
        return host == "localhost" or host.endswith(".local")


def check_url(text):
    """La dirección como se usa, o ValueError con lo que le pasa."""
    text = text.strip().rstrip("/")
    try:
        found = urllib.parse.urlsplit(text)
        host, _ = (found.hostname or "").lower(), found.port
    except ValueError:
        host = ""
    if not host or found.scheme not in ("http", "https"):
        raise ValueError("Escribe la dirección completa, por ejemplo https://nube.ejemplo.org/remote.php/dav/files/usuario")
    if found.username or found.password:
        raise ValueError("Quita el usuario y la contraseña de la dirección: van en sus casillas.")
    if found.query or found.fragment:
        raise ValueError("La dirección no puede llevar «?» ni «#».")
    if found.scheme == "http" and not is_local(host):
        raise ValueError("Con http:// la contraseña viaja sin cifrar. Fuera de tu red local usa https://.")
    return text


class Client:
    def __init__(self, url, user, password, stop=None):
        found = urllib.parse.urlsplit(check_url(url))
        self.secure, self.host, self.port = found.scheme == "https", found.hostname, found.port
        self.base = urllib.parse.quote(urllib.parse.unquote(found.path), safe="/~@!$&'()*+,;=:")
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self.stop = stop

    def _ask(self, method, path, body=None, headers=(), good=(200, 201, 204, 207), into=None, limit=LARGEST_LISTING):
        """(código, cabeceras, datos). body: bytes o una ruta; into: ruta donde dejar lo que baja."""
        where = self.base + "/" + urllib.parse.quote(path) if path else self.base + "/"
        sent = {"Authorization": self.auth, "User-Agent": "LightScriptor", **dict(headers)}
        link = (http.client.HTTPSConnection(self.host, self.port, timeout=SECONDS, context=ssl.create_default_context()) if self.secure
                else http.client.HTTPConnection(self.host, self.port, timeout=SECONDS))
        source = None
        try:
            if isinstance(body, Path):
                source = open(body, "rb")
                sent["Content-Length"] = str(os.path.getsize(body))
            link.request(method, where, body=self._pieces(source) if source else body, headers=sent, encode_chunked=False)
            back = link.getresponse()
            if back.status in good:
                if into:
                    with open(into, "wb") as writer:
                        got = sum(writer.write(piece) for piece in self._pieces(back))
                    size = back.headers.get("Content-Length")
                    if size and size.isdigit() and got != int(size):
                        raise Offline("La descarga se cortó a mitad.")
                    return back.status, back.headers, b""
                data = back.read(limit + 1)
                if len(data) > limit:
                    raise DavError("La respuesta del servidor es demasiado grande.")
                return back.status, back.headers, data
            raise self._error(back)
        except ssl.SSLCertVerificationError as e:
            raise DavError("El certificado del servidor no es de fiar: no se envía la contraseña.") from e
        except (http.client.HTTPException, ConnectionError, TimeoutError, ssl.SSLError) as e:
            raise Offline("No se pudo hablar con el servidor. ¿Hay conexión?") from e
        except OSError as e:
            if isinstance(e, DavError) or e.filename:  # e.filename: el disco de aquí, no la red
                raise
            raise Offline("No se encuentra el servidor. ¿Hay conexión?") from e
        finally:
            if source:
                source.close()
            link.close()

    def _pieces(self, reader):
        while piece := reader.read(CHUNK):
            if self.stop and self.stop.is_set():
                raise Offline("Cancelado.")
            yield piece

    @staticmethod
    def _error(back):
        code = back.status
        if code == 412:
            return Changed("Otro equipo lo cambió antes.", code)
        if code in (408, 423, 425, 429) or code >= 500 and code not in (501, 505, 507):
            return Offline(f"El servidor no puede ahora (HTTP {code}).", code)
        text = {401: "El servidor no acepta el usuario o la contraseña.", 403: "El servidor no deja escribir ahí.",
                404: "Esa carpeta no existe en el servidor.", 405: "Esa dirección no es una carpeta WebDAV.",
                413: "El libro es demasiado grande para el servidor.", 507: "No queda espacio en el servidor."}.get(code)
        if 300 <= code < 400:
            text = "El servidor manda a otra dirección. Escribe la definitiva."
        return DavError(text or f"El servidor contestó HTTP {code}.", code)

    def read(self, path):
        """(datos, seña de la versión) de un archivo pequeño, o (None, "") si no está."""
        for wait in (1.2, 1.2, 0):
            try:
                _, headers, data = self._ask("GET", path, good=(200,), limit=2 ** 20)
            except DavError as e:
                if e.code == 404:
                    return None, ""
                raise
            etag = headers.get("ETag") or ""
            if not etag.startswith("W/"):
                return data, etag
            time.sleep(wait)  # Apache da una seña débil, que no sirve de condición, hasta un segundo después de escribir
        return data, ""

    def download(self, path, target):
        """Baja a target, entero o nada."""
        part = partial_path(target)
        try:
            self._ask("GET", path, good=(200,), into=part)
            os.replace(part, target)
        finally:
            Path(part).unlink(missing_ok=True)

    def write(self, path, body, etag=None):
        """Sube body (bytes o Path). etag: "" solo si no existe; otra, solo si sigue siendo esa versión. Si no, Changed."""
        rule = {} if etag is None else {"If-None-Match": "*"} if etag == "" else {"If-Match": etag}
        self._ask("PUT", path, body, {"Content-Type": "application/octet-stream", **rule})

    def folder(self, path):
        """Crea la carpeta y las que falten por encima."""
        done = ""
        for name in path.split("/"):
            done = f"{done}/{name}".lstrip("/")
            self._ask("MKCOL", done, good=(201, 405))  # 405: ya estaba

    def delete(self, path):
        self._ask("DELETE", path, good=(200, 202, 204, 404))

    def listing(self, path):
        """[Item] de una carpeta; vacío si no existe."""
        ask = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getcontentlength/><d:getlastmodified/>'
               b"</d:prop></d:propfind>")
        try:
            _, _, data = self._ask("PROPFIND", path + "/" if path else "", ask, {"Depth": "1", "Content-Type": "application/xml"}, good=(207,))
            root = ElementTree.fromstring(data)
        except ElementTree.ParseError as e:
            raise DavError("Esa dirección no es una carpeta WebDAV.") from e
        except DavError as e:
            if e.code == 404:
                return []
            raise
        here, out = urllib.parse.unquote(f"{self.base}/{path}").strip("/"), []
        for node in root.iter("{DAV:}response"):
            whole = urllib.parse.unquote(urllib.parse.urlsplit(node.findtext("{DAV:}href") or "").path).strip("/")
            name = whole.rpartition("/")[2]
            if whole == here or not re.fullmatch(r"[\w.() -]{1,200}", name):
                continue
            size, at = node.findtext(".//{DAV:}getcontentlength") or "", node.findtext(".//{DAV:}getlastmodified")
            try:
                when = parsedate_to_datetime(at).timestamp() if at else 0
            except ValueError:
                when = 0
            out.append(Item(name, node.find(".//{DAV:}collection") is not None, int(size) if size.isdigit() else 0, when))
        return out
