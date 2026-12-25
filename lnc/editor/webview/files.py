"""Los archivos del EPUB que se muestra, sin Qt: rutas seguras, la CSP, notas y el capítulo de varios archivos."""
import posixpath
import re
import zipfile

# Lo que Chromium guarda en memoria entre cargas de la misma ruta (_Zip): las ilustraciones, que tardan en
# descodificarse. Si una cambia, se vacía su caché (EpubView.open_url)
CACHED = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg")
# Solo lo del propio EPUB: ni scripts del libro, ni red, ni archivos del equipo, ni <base> externo
CSP_META = (b'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'none\'; '
            b"object-src 'none'; connect-src 'none'; form-action 'none'; frame-src 'none'; base-uri 'none'; "
            b"style-src epub: 'unsafe-inline'; img-src epub: data: blob:; "
            b'media-src epub: data:; font-src epub: data:"/>')
# Salta comentarios XML y atributos con «>» entre comillas para no inyectar la CSP dentro de un comentario o atributo
_COMMENT_OR_HEAD = re.compile(rb'<!--[\s\S]*?-->|<head(?:\s+(?:[^>"\']|"[^"]*"|\'[^\']*\')*)?>', re.I)
_COMMENT_OR_HTML = re.compile(rb'<!--[\s\S]*?-->|<html(?:\s+(?:[^>"\']|"[^"]*"|\'[^\']*\')*)?>', re.I)
MEDIA = {".xhtml": "application/xhtml+xml", ".html": "text/html", ".htm": "text/html", ".css": "text/css",
         ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".svg": "image/svg+xml",
         ".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff", ".woff2": "font/woff2"}


def _clean_zip_path(raw):
    """Normaliza una ruta del zip y descarta «..», absolutas o nulas."""
    if not raw or "\x00" in raw:
        return None
    norm = posixpath.normpath(raw.replace("\\", "/").lstrip("/"))
    if norm in ("", ".") or norm == ".." or norm.startswith("../") or norm.startswith("/"):
        return None
    return norm


def _inject_csp(data):
    """Inserta CSP_META tras <head> real (ignorando comentarios y atributos con «>») o crea <head> si falta."""
    for m in _COMMENT_OR_HEAD.finditer(data):
        if not m[0].startswith(b"<!--"):
            return data[:m.end()] + CSP_META + data[m.end():]
    for m in _COMMENT_OR_HTML.finditer(data):
        if not m[0].startswith(b"<!--"):
            return data[:m.end()] + b"<head>" + CSP_META + b"</head>" + data[m.end():]
    return CSP_META + data


def note_html(xhtml, note_id):
    """HTML de dentro del elemento con id note_id en xhtml, sin el enlace de vuelta a la llamada ("" si no está)."""
    import re
    start = re.search(r'<([\w:]+)\b[^>]*\bid="%s"[^>]*>' % re.escape(note_id), xhtml) if note_id else None
    if not start:
        return ""
    tag, depth, pos = start[1], 1, start.end()
    for m in re.compile(r"<(/?)%s\b[^>]*?(/?)>" % re.escape(tag)).finditer(xhtml, pos):
        if m[2]:  # <tag/>: no abre ni cierra
            continue
        depth += -1 if m[1] else 1
        if depth == 0:
            inner = xhtml[pos:m.start()]
            # la flecha de vuelta (↩ o «Volver») no sirve en el recuadro
            return re.sub(r'<a\b[^>]*(?:backlink|doc-backlink|rearnote)[^>]*>.*?</a>', "", inner, flags=re.S).strip()
    return ""


def merge_files(files, order, base):
    """El archivo base con el <body> de los demás de order delante o detrás, en su orden: un capítulo de varios
    archivos (portadilla y texto) en una sola página, con la hoja de estilo del de texto."""
    import re

    def inner(name):
        text = files.get(name, b"").decode("utf-8", "replace")
        m = re.search(r"<body\b[^>]*>(.*)</body>", text, re.S)
        return m[1] if m else ""
    at = order.index(base)
    text = files[base].decode("utf-8", "replace")
    before, after = "".join(inner(n) for n in order[:at]), "".join(inner(n) for n in order[at + 1:])
    text = re.sub(r"(<body\b[^>]*>)", lambda m: m[1] + before, text, count=1)
    cut = text.rfind("</body>")
    return (text[:cut] + after + text[cut:]).encode("utf-8")


def section_path(data):
    """Ruta en el zip de la sección de un EPUB de vista previa: la segunda del spine (la primera es la portada)."""
    import io

    from lnc.motor import faithful
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        _, _, items, order, _ = faithful.package(z)
    paths = [items[i][0] for i in order if "html" in items[i][1]]
    return paths[1] if len(paths) > 1 else paths[0]
