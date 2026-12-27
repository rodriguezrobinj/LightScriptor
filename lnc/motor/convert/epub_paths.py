"""A qué archivo del EPUB lleva un enlace. Lo usan la lectura, la escritura, la revisión y el PDF: con reglas distintas en
cada sitio, un mismo enlace valía para uno y estaba roto para otro."""

import posixpath
import re
import urllib.parse

_OUTSIDE = re.compile(r"[a-z][a-z0-9+.-]*:|//", re.I)  # https:, mailto:, data:… y «//sitio/ruta»


def resolve(base, href):
    """(archivo del zip, ancla) de un enlace escrito en el archivo base, o None si no lleva a un archivo del libro.

    La ruta, la consulta («?v=1», que no es parte del nombre) y el ancla se separan antes de decodificar, y cada una se
    decodifica una vez: «a%23b.png» es el archivo «a#b.png». Un href que se vaya a escribir se deja como estaba."""
    href = href.strip()
    if _OUTSIDE.match(href):
        return None
    path, _, anchor = href.partition("#")
    path = urllib.parse.unquote(path.partition("?")[0])
    file = posixpath.normpath(posixpath.join(posixpath.dirname(base), path)).lstrip("/") if path else base
    return file, urllib.parse.unquote(anchor)


def zip_path(base, href):
    """Solo el archivo de resolve. Un enlace de fuera del libro vuelve igual: no es el nombre de ningún archivo suyo."""
    target = resolve(base, href)
    return target[0] if target else href
