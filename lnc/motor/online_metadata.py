"""Búsqueda de metadatos por volumen en RanobeDB y traducción rápida de la sinopsis."""

import html
import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from lnc.motor import convert, translate

RANOBEDB_API = "https://ranobedb.org/api/v0"


def _get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "LightScriptor"})
    with urllib.request.urlopen(req, timeout=timeout) as reply:
        return json.load(reply)


def _clean_desc(text):
    text = re.sub(r"<br\s*/?>", "\n", str(text or ""), flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _format_date(raw):
    """Normaliza fechas de RanobeDB (AAAAMMDD entero o ISO) a AAAA-MM-DD."""
    s = str(raw or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    m = re.match(r"(\d{4}-\d{2}-\d{2}|\d{4})", s)
    return m.group(1) if m else ""


def _parse_ranobedb_books(data, volume=""):
    """Convierte la respuesta /api/v0/books de RanobeDB en resultados compatibles con pick_online/apply_online."""
    books = data.get("books") if isinstance(data, dict) else []
    if not isinstance(books, list):
        return []
    wanted_vol = str(volume or "").strip().lstrip("0")
    out = []
    for b in books[:12]:
        if not isinstance(b, dict):
            continue
        title = str(b.get("title") or "").strip()
        orig = str(b.get("title_orig") or "").strip()
        romaji = str(b.get("romaji") or "").strip()
        editions = b.get("editions") or []
        staff_list = editions[0].get("staff") if editions and isinstance(editions[0], dict) else b.get("staff") or []
        author = illustrator = ""
        for person in staff_list or ():
            if not isinstance(person, dict):
                continue
            role = str(person.get("role_type") or person.get("role") or "").lower()
            name = str(person.get("romaji") or person.get("name") or "").strip()
            if not name:
                continue
            if not author and any(k in role for k in ("author", "story", "writer")):
                author = name
            elif not illustrator and any(k in role for k in ("artist", "illust")):
                illustrator = name
        date = _format_date(b.get("c_release_date") or (editions[0].get("release_date") if editions else ""))
        # El ISBN está en cada edición publicada (releases[].isbn13); la impresa en el idioma del libro, primero
        releases = [r for r in b.get("releases") or () if isinstance(r, dict) and r.get("isbn13")]
        releases.sort(key=lambda r: (r.get("lang") != b.get("lang"), r.get("format") != "print"))
        isbn = str(b.get("isbn") or (releases[0]["isbn13"] if releases else "") or "").strip()
        desc = _clean_desc(b.get("description") or (b.get("series") or {}).get("description") or "")
        year = date[:4] if date else ""
        label = (title or romaji or orig) + (f" ({year})" if year else "")
        if orig and orig != title:
            label += f" · {orig}"
        item = {
            "name": label,
            "title": title,
            "author": author,
            "illustrator": illustrator,
            "original_title": orig,
            "romaji_title": romaji,
            "author_native": "",
            "illustrator_native": "",
            "subjects": "",
            "date": date,
            "isbn": isbn,
            "description": desc,
            "characters": [],
            "source": "RanobeDB",
        }
        # Si coincide el número de volumen buscado, sube al principio
        score = 1 if wanted_vol and re.search(rf"(?<!\d)0*{re.escape(wanted_vol)}(?!\d)", label) else 0
        out.append((score, item))
    out.sort(key=lambda pair: -pair[0])
    return [item for _, item in out]


DETAILS = 6  # libros de la lista cuyo detalle se pide: la búsqueda no trae autor, ISBN ni sinopsis
DETAIL_TIMEOUT = 8  # por detalle; van en paralelo, así que una red lenta no suma 6 × 15 s


def _detail(book_id):
    """El libro completo de /book/{id}, o None si no llega: sin detalle vale el resultado de la lista."""
    try:
        detail = _get_json(f"{RANOBEDB_API}/book/{int(book_id)}", timeout=DETAIL_TIMEOUT).get("book")
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return detail if isinstance(detail, dict) else None


def lookup_ranobedb(series, volume=""):
    """Busca metadatos por volumen en RanobeDB (API pública, sin clave). Corre en el proceso de trabajo."""
    query = f"{series} {volume}".strip() if volume else series.strip()
    url = f"{RANOBEDB_API}/books?{urllib.parse.urlencode({'q': query, 'limit': 12})}"
    try:
        data = _get_json(url, timeout=15)
    except (OSError, ValueError) as e:
        raise convert.BookError(f"No se pudo consultar RanobeDB: {e}") from e
    books = data.get("books") if isinstance(data, dict) else None
    if isinstance(books, list):
        # /book/{id} trae ediciones con su equipo, publicaciones con ISBN y la sinopsis
        wanted = [n for n, b in enumerate(books[:DETAILS]) if isinstance(b, dict) and b.get("id")]
        with ThreadPoolExecutor(max_workers=4) as pool:
            details = list(pool.map(_detail, [books[n]["id"] for n in wanted]))
        for n, detail in zip(wanted, details):
            if detail:
                books[n] = {**books[n], **detail}
    return _parse_ranobedb_books(data, volume=volume)


GOOGLE = "Google (gratis, sin clave)"


def translate_synopsis_text(text, prefs, dst="es"):
    """Traduce una sinopsis párrafo a párrafo con el motor configurado (o Google gratis si falta clave).
    Devuelve (traducción, motor usado): la ventana avisa si no fue el elegido."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", str(text or "").strip()) if p.strip()]
    if not paragraphs:
        return "", ""
    prefs = prefs if isinstance(prefs, dict) else {}
    engine = str(prefs.get("engine") or "")
    info = translate.ENGINES.get(engine)
    api_key = ""
    model = ""
    base = ""
    if info:
        keys = prefs.get("keys") if isinstance(prefs.get("keys"), dict) else {}
        models = prefs.get("models") if isinstance(prefs.get("models"), dict) else {}
        api_key = translate.unprotect(keys.get(engine, "")) if info.get("key") else ""
        model = str(models.get(engine) or info.get("model") or "")
        base = str(prefs.get("base") or info.get("base") or "")
        if info.get("key") and not api_key:
            engine = GOOGLE
    else:
        engine = GOOGLE
    try:
        translated = translate.translate(engine, paragraphs, "auto", dst, api_key=api_key, model=model, base=base)
    except translate.TranslateError as e:
        raise convert.BookError(str(e)) from e
    return "\n\n".join(translated), engine
