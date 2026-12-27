"""Archivos añadidos manualmente al EPUB desde el explorador «Archivos» del editor."""

import html
import io
import mimetypes
import posixpath
import re
import zipfile
from pathlib import Path

EXTRA_XHTML_EXTS = (".xhtml", ".html", ".htm")
EXTRA_CSS_EXTS = (".css",)
EXTRA_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".bmp")
EXTRA_FONT_EXTS = (".ttf", ".otf", ".woff", ".woff2")
EXTRA_TEXT_EXTS = (
    ".xhtml", ".html", ".htm", ".css", ".xml", ".svg", ".js", ".json",
    ".txt", ".ncx", ".opf", ".smil", ".pls", ".md", ".csv",
)
EXTRA_SECTIONS = ("Texto", "Estilos", "Imágenes", "Tipos de letra", "Miscelánea")

# Media types estándar de EPUB 3 y equivalentes seguros para EPUB 2
EXTRA_MEDIA_TYPES = {
    ".xhtml": "application/xhtml+xml",
    ".html": "application/xhtml+xml",
    ".htm": "application/xhtml+xml",
    ".css": "text/css",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".js": "application/javascript",
    ".json": "application/json",
    ".xml": "application/xml",
    ".txt": "text/plain",
    ".md": "text/plain",
    ".csv": "text/csv",
    ".smil": "application/smil+xml",
    ".pls": "application/pls+xml",
    ".ncx": "application/x-dtbncx+xml",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".ogg": "audio/ogg",
}
EPUB2_FONT_MEDIA = {
    ".ttf": "application/x-font-ttf",
    ".otf": "application/vnd.ms-opentype",
}

_BAD_SEGMENT = re.compile(r'[<>:"|?*\x00-\x1f]')
_HEAD_END = re.compile(r"</(\w+:)?head>", re.I)


def extra_section(path):
    """Sección del explorador «Archivos» a la que corresponde path por su extensión."""
    low = str(path or "").lower()
    if low.endswith(EXTRA_XHTML_EXTS):
        return "Texto"
    if low.endswith(EXTRA_CSS_EXTS):
        return "Estilos"
    if low.endswith(EXTRA_IMAGE_EXTS):
        return "Imágenes"
    if low.endswith(EXTRA_FONT_EXTS):
        return "Tipos de letra"
    return "Miscelánea"


def is_extra_xhtml(path):
    return str(path or "").lower().endswith(EXTRA_XHTML_EXTS)


def is_extra_css(path):
    return str(path or "").lower().endswith(EXTRA_CSS_EXTS)


def is_extra_text(path, data=None):
    """¿El archivo se guarda y edita como texto UTF-8 (en la revisión) o como binario (en sidefiles)?"""
    low = str(path or "").lower()
    if low.endswith(EXTRA_IMAGE_EXTS) and not low.endswith(".svg"):
        return False
    if low.endswith(EXTRA_FONT_EXTS):
        return False
    if data is None:
        return low.endswith(EXTRA_TEXT_EXTS)
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def extra_media_type(path, explicit="", epub2=False):
    """media-type para el manifiesto del OPF."""
    ext = posixpath.splitext(str(path or "").lower())[1]
    if epub2 and ext in EPUB2_FONT_MEDIA:
        return EPUB2_FONT_MEDIA[ext]
    if explicit and "/" in str(explicit):
        return str(explicit).strip()
    if ext in EXTRA_MEDIA_TYPES:
        return EXTRA_MEDIA_TYPES[ext]
    guessed, _ = mimetypes.guess_type(str(path or ""))
    return guessed or "application/octet-stream"


def normalize_extra_path(raw_path, root_dir=""):
    """Normaliza barras y antepone root_dir (la carpeta del OPF) si la ruta es relativa a ella."""
    cleaned = str(raw_path or "").replace("\\", "/").strip().lstrip("/")
    root = str(root_dir or "").replace("\\", "/").strip().strip("/")
    if not cleaned:
        return ""
    if root and not (cleaned.lower() == root.lower() or cleaned.lower().startswith(root.lower() + "/")):
        return f"{root}/{cleaned}"
    return cleaned


def validate_extra_path(raw_path, root_dir="", existing=(), ignore=None):
    """Valida una ruta dentro del EPUB. Devuelve (ruta_normalizada, aviso_en_español_o_vacío)."""
    raw = str(raw_path or "").replace("\\", "/").strip()
    if not raw:
        return "", "Escribe un nombre de archivo."
    if raw.endswith("/"):
        return "", "El nombre debe acabar en un archivo, no en una carpeta."
    if raw.startswith("/"):
        raw = raw.lstrip("/")
    root = str(root_dir or "").replace("\\", "/").strip().strip("/")
    # Si el usuario ya escribió la carpeta raíz (p. ej. OEBPS/extra.xhtml), se respeta tal cual
    parts_raw = raw.split("/")
    if any(p in ("", ".", "..") or _BAD_SEGMENT.search(p) for p in parts_raw):
        return "", "La ruta contiene carpetas vacías o caracteres no válidos."
    path = normalize_extra_path(raw, root)
    parts = path.split("/")
    if any(p in ("", ".", "..") or _BAD_SEGMENT.search(p) for p in parts):
        return "", "La ruta contiene caracteres no válidos."
    low = path.lower()
    if low == "mimetype" or low.startswith("meta-inf/") or low == "meta-inf":
        return "", "Esa ubicación está reservada para el paquete EPUB."
    if root and not low.startswith(root.lower() + "/"):
        return "", f"El archivo debe quedar dentro de «{root}/»."
    if parts[-1].strip() in ("", ".", ".."):
        return "", "Escribe un nombre de archivo válido."
    taken = {str(p).lower() for p in existing}
    if ignore:
        taken.discard(str(ignore).lower())
    if low in taken:
        return "", "Ya existe un archivo con ese nombre en el EPUB."
    return path, ""


def valid_spine_placement(value):
    """Valida la posición elegida en el orden de lectura (<spine>)."""
    text = str(value or "end").strip()
    if text in ("start", "end", "none"):
        return text
    if text.startswith(("after:", "before:")) and text.partition(":")[2].strip():
        return text
    return "end"


def clean_extra_files(raw, allowed_file=None):
    """Valida el mapa {ruta_epub: entrada} de archivos añadidos manualmente (de memoria o .lnepub.json)."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, entry in raw.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        path = key.replace("\\", "/").strip().lstrip("/")
        parts = path.split("/")
        if (not path or path.endswith("/") or path.lower() == "mimetype"
                or path.lower().startswith("meta-inf/")
                or any(p in ("", ".", "..") or _BAD_SEGMENT.search(p) for p in parts)):
            continue
        clean = {}
        if isinstance(entry.get("text"), str):
            clean["text"] = entry["text"]
        elif isinstance(entry.get("data"), (bytes, bytearray)):
            clean["data"] = bytes(entry["data"])
        elif isinstance(entry.get("file"), str) and entry["file"].strip():
            stored = entry["file"].strip()
            if allowed_file is not None and not allowed_file(stored):
                continue
            clean["file"] = stored
        else:
            continue
        if isinstance(entry.get("media"), str) and "/" in entry["media"]:
            clean["media"] = entry["media"].strip()
        if is_extra_xhtml(path):
            clean["spine"] = valid_spine_placement(entry.get("spine", "end"))
        elif is_extra_css(path):
            clean["link"] = bool(entry.get("link", False))
        out[path] = clean
    return out


def copy_extra_files(raw):
    """Copia superficial de cada entrada de extra_files."""
    return {str(k): dict(v) for k, v in (raw or {}).items() if isinstance(v, dict)}


def extra_file_bytes(entry):
    """Bytes reales de una entrada de extra_files, o None si el archivo en disco ya no existe."""
    if not isinstance(entry, dict):
        return None
    if isinstance(entry.get("text"), str):
        return entry["text"].encode("utf-8")
    if isinstance(entry.get("data"), (bytes, bytearray)):
        return bytes(entry["data"])
    if isinstance(entry.get("file"), str):
        try:
            return Path(entry["file"]).read_bytes()
        except OSError:
            return None
    return None


def asset_extra_files(extra_files):
    """Solo los recursos (CSS, imágenes, fuentes, miscelánea), sin páginas XHTML extra (vistas de un capítulo)."""
    return {k: dict(v) for k, v in (extra_files or {}).items() if not is_extra_xhtml(k) and isinstance(v, dict)}


def linked_extra_css(extra_files):
    """[(ruta, texto)] de las hojas de estilo añadidas con «Enlazar en los capítulos» activo."""
    out = []
    for path, entry in (extra_files or {}).items():
        if is_extra_css(path) and isinstance(entry, dict) and entry.get("link"):
            data = extra_file_bytes(entry)
            if data is not None:
                out.append((path, data.decode("utf-8", "replace")))
    return out


def default_extra_folder(section, existing_paths, root_dir="OEBPS"):
    """Carpeta sugerida dentro del EPUB para un archivo nuevo de section, imitando la estructura del libro."""
    root = str(root_dir or "").strip("/")
    prefix = f"{root}/" if root else ""
    dirs = []
    for p in sorted(existing_paths):
        if extra_section(p) == section and (not prefix or p.startswith(prefix)):
            folder = posixpath.dirname(p)
            # Evitar sugerir la carpeta interna lnc/ o la portada suelta en la raíz para «Imágenes»
            rel_folder = folder[len(prefix):] if prefix and folder.startswith(prefix) else folder
            if rel_folder and rel_folder.split("/", 1)[0] == "lnc":
                continue
            if section == "Imágenes" and folder == root and posixpath.basename(p).lower() in (
                "cover.jpg", "cover.jpeg", "cover.png", "portada.jpg", "portada.png"
            ):
                continue
            dirs.append(folder)
    if dirs:
        # La carpeta más usada en esa sección (desempate determinista: subcarpeta antes que raíz)
        return max(dict.fromkeys(dirs), key=lambda d: (dirs.count(d), d != root))
    sub = {"Imágenes": "img", "Tipos de letra": "fonts"}.get(section, "")
    return posixpath.join(root, sub) if (root and sub) else (root or sub)


def unique_extra_name(folder, base_name, existing_paths):
    """Nombre único dentro de folder (p. ej. pagina.xhtml -> pagina2.xhtml) sin pisar existing_paths."""
    stem, ext = posixpath.splitext(base_name)
    taken = {str(p).lower() for p in existing_paths}
    n = 1
    while True:
        candidate = f"{stem}{'' if n == 1 else n}{ext}"
        full = posixpath.join(folder, candidate) if folder else candidate
        if full.lower() not in taken:
            return full
        n += 1


def rel_href(from_path, to_path):
    """Ruta relativa POSIX desde from_path hasta to_path dentro del ZIP."""
    base = posixpath.dirname(from_path) or "."
    return posixpath.relpath(to_path, base)


def default_extra_content(path, lang="es", epub2=False, css_paths=()):
    """Contenido inicial limpio y válido para un archivo creado desde cero."""
    low = str(path or "").lower()
    stem = posixpath.splitext(posixpath.basename(path))[0]
    title = html.escape(stem.replace("_", " ").replace("-", " ").strip().capitalize() or "Página")
    if low.endswith(EXTRA_XHTML_EXTS):
        links = "".join(f'<link rel="stylesheet" type="text/css" href="{rel_href(path, css)}"/>\n'
                        for css in css_paths)
        if epub2:
            return (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
                '"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
                f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{html.escape(lang)}">\n'
                f"<head>\n<title>{title}</title>\n{links}</head>\n"
                f"<body>\n<h1>{title}</h1>\n<p></p>\n</body>\n</html>\n"
            )
        return (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            "<!DOCTYPE html>\n"
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'xml:lang="{html.escape(lang)}" lang="{html.escape(lang)}">\n'
            f"<head>\n<title>{title}</title>\n{links}</head>\n"
            f"<body>\n<h1>{title}</h1>\n<p></p>\n</body>\n</html>\n"
        )
    if low.endswith(".css"):
        return "/* Hoja de estilo personalizada */\n"
    if low.endswith(".svg"):
        return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">\n</svg>\n'
    if low.endswith(".xml"):
        return '<?xml version="1.0" encoding="utf-8"?>\n<root/>\n'
    if low.endswith(".json"):
        return "{\n}\n"
    if low.endswith(".js"):
        return "// Script personalizado\n"
    return ""


def xhtml_properties(data, epub2=False):
    """Atributo properties de EPUB 3 para un XHTML que contiene <svg> o <script>."""
    if epub2 or not data:
        return ""
    props = []
    if b"<svg" in data:
        props.append("svg")
    if b"<script" in data:
        props.append("scripted")
    return f' properties="{" ".join(props)}"' if props else ""


def prepare_extra_entries(extra_files, existing_paths, root_dir="", epub2=False):
    """Prepara las entradas válidas de extra_files para escribirlas en un EPUB.
    Devuelve ([(ruta_zip, href_rel_opf, bytes, media_type, props_attr, entry)], [rutas_css_enlazadas])."""
    taken = {str(p).lower() for p in existing_paths}
    root = str(root_dir or "").strip("/")
    opf_path = f"{root}/content.opf" if root else "content.opf"
    entries, linked = [], []
    for raw_path, entry in clean_extra_files(extra_files).items():
        data = extra_file_bytes(entry)
        if data is None:
            continue
        zip_path = normalize_extra_path(raw_path, root)
        if not zip_path or zip_path.lower() in taken:
            continue
        taken.add(zip_path.lower())
        media = extra_media_type(zip_path, entry.get("media", ""), epub2=epub2)
        props = xhtml_properties(data, epub2=epub2) if media == "application/xhtml+xml" else ""
        href = rel_href(opf_path, zip_path)
        entries.append((zip_path, href, data, media, props, entry))
        if is_extra_css(zip_path) and entry.get("link"):
            linked.append(zip_path)
    return entries, linked


def place_extra_in_spine(base_spine, extra_items):
    """Coloca páginas XHTML añadidas en base_spine ([(ruta, itemref)]) según su posición elegida.
    extra_items: [(ruta, itemref, placement)]. Preserva el orden relativo cuando varios comparten ancla."""
    out = list(base_spine)
    start_count = 0
    after_counts = {}
    for path, ref, raw_place in extra_items:
        place = valid_spine_placement(raw_place)
        if place == "none":
            continue
        if place == "start":
            out.insert(start_count, (path, ref))
            start_count += 1
        elif place.startswith("before:"):
            target = place[7:]
            idx = next((i for i, (p, _) in enumerate(out) if p == target), None)
            if idx is None:
                out.append((path, ref))
            else:
                out.insert(idx, (path, ref))
        elif place.startswith("after:"):
            target = place[6:]
            idx = next((i for i, (p, _) in enumerate(out) if p == target), None)
            if idx is None:
                out.append((path, ref))
            else:
                shift = after_counts.get(target, 0)
                out.insert(idx + 1 + shift, (path, ref))
                after_counts[target] = shift + 1
        else:
            out.append((path, ref))
    return out


def inject_css_links(xhtml, xhtml_path, css_paths):
    """Inserta <link rel="stylesheet"> antes de </head> para las hojas en css_paths que aún no estén enlazadas."""
    if not css_paths or not xhtml:
        return xhtml
    extra = []
    for css in css_paths:
        href = rel_href(xhtml_path, css)
        if f'href="{href}"' in xhtml or f"href='{href}'" in xhtml:
            continue
        extra.append(f'<link href="{href}" rel="stylesheet" type="text/css"/>')
    if not extra:
        return xhtml
    joined = "".join(extra)
    return _HEAD_END.sub(lambda m: joined.replace("<link", f"<{m[1] or ''}link") + m[0], xhtml, count=1)


def rename_extra_file(extra_files, old_path, new_path):
    """Renombra old_path -> new_path conservando orden, contenido y referencias de posición en spine."""
    if old_path not in extra_files:
        return copy_extra_files(extra_files)
    old_ext = posixpath.splitext(old_path.lower())[1]
    new_ext = posixpath.splitext(new_path.lower())[1]
    out = {}
    for path, raw_entry in extra_files.items():
        entry = dict(raw_entry)
        target_path = new_path if path == old_path else path
        if path == old_path:
            if new_ext != old_ext:
                entry.pop("media", None)
            if is_extra_xhtml(target_path):
                entry.setdefault("spine", "end")
                entry.pop("link", None)
            elif is_extra_css(target_path):
                entry.setdefault("link", False)
                entry.pop("spine", None)
            else:
                entry.pop("spine", None)
                entry.pop("link", None)
        spine = entry.get("spine")
        if isinstance(spine, str):
            if spine == f"after:{old_path}":
                entry["spine"] = f"after:{new_path}"
            elif spine == f"before:{old_path}":
                entry["spine"] = f"before:{new_path}"
        out[target_path] = entry
    return out


def overlay_epub_bytes(epub_path, extra_files, css_overrides=None):
    """Copia en memoria un EPUB inyectando extra_files y css_overrides (para vistas previa rápidas sin tocar el disco)."""
    extra = clean_extra_files(extra_files)
    overrides = css_overrides or {}
    if not extra and not overrides:
        return Path(epub_path).read_bytes()
    linked = [path for path, entry in extra.items() if is_extra_css(path) and entry.get("link")]
    buf = io.BytesIO()
    with zipfile.ZipFile(epub_path) as src, zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as dst:
        seen = set()
        for info in src.infolist():
            name = info.filename
            seen.add(name)
            if name in extra:
                data = extra_file_bytes(extra[name])
                dst.writestr(name, data if data is not None else src.read(name))
            elif name in overrides and isinstance(overrides[name], str):
                text = overrides[name]
                if linked and is_extra_xhtml(name):
                    text = inject_css_links(text, name, linked)
                dst.writestr(name, text.encode("utf-8"))
            else:
                raw = src.read(name)
                if linked and is_extra_xhtml(name):
                    text = inject_css_links(raw.decode("utf-8", "replace"), name, linked)
                    dst.writestr(name, text.encode("utf-8"))
                else:
                    dst.writestr(name, raw)
        for path, entry in extra.items():
            if path not in seen:
                data = extra_file_bytes(entry)
                if data is not None:
                    dst.writestr(path, data)
    return buf.getvalue()
