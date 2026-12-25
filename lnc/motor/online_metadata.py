"""Búsqueda de metadatos en línea y traducción rápida de la sinopsis."""

import html
import http.client
import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from lnc.motor import convert, translate
from lnc.motor.series import volume_number

RANOBEDB_API = "https://ranobedb.org/api/v0"
_VOLUME = re.compile(r"\b(?:vol(?:ume[n]?)?\.?|tomo)\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)", re.I)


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


def _title_volume(title):
    """Prefiere la mención explícita del tomo a los demás números del título."""
    numbers = _VOLUME.findall(title)
    return volume_number(next((named for named, _ in numbers if named), numbers[-1][1])) if numbers else None


def _parse_ranobedb_books(data, volume=""):
    """Convierte la respuesta /api/v0/books de RanobeDB en resultados compatibles con pick_online/apply_online."""
    books = data.get("books") if isinstance(data, dict) else []
    if not isinstance(books, list):
        return []
    wanted_vol = volume_number(volume)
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
        score = wanted_vol is not None and any(_title_volume(name) == wanted_vol for name in (title, romaji, orig))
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


def _isbn(values):
    """Prefiere el ISBN-13 cuando hay varias ediciones."""
    numbers = [str(value).replace("-", "").strip() for value in values if value]
    return next((number for number in numbers if len(number) == 13 and number.isdigit()),
                numbers[0] if numbers else "")


def _book_item(title, author, subjects, date, isbn, description, source):
    return {
        "name": title + (f" ({date[:4]})" if date else "") + (f" · {author}" if author else ""),
        "title": title, "author": author, "illustrator": "", "original_title": "",
        "romaji_title": "", "author_native": "", "illustrator_native": "",
        "subjects": subjects, "date": date, "isbn": isbn, "description": description,
        "characters": [], "source": source,
    }


def _work_isbn(values):
    """Open Library junta todas las ediciones de la obra: solo hay ISBN fiable si es una sola."""
    numbers = {str(value).replace("-", "").strip() for value in values if value}
    isbn13 = {number for number in numbers if len(number) == 13 and number.isdigit()}
    return isbn13.pop() if len(isbn13) == 1 else ""


def _parse_openlibrary(data):
    """Convierte los resultados de búsqueda de Open Library."""
    docs = data.get("docs") if isinstance(data, dict) else None
    if not isinstance(docs, list):
        return []
    out = []
    for book in docs:
        if not isinstance(book, dict) or not book.get("title"):
            continue
        authors = book.get("author_name") or []
        subjects = book.get("subject") or []
        out.append(_book_item(str(book["title"]).strip(), ", ".join(authors[:3]),
                              ", ".join(subjects[:10]), _format_date(book.get("first_publish_year")),
                              _work_isbn(book.get("isbn") or []), "", "Open Library"))
    return out


def _parse_googlebooks(data):
    """Convierte los resultados de búsqueda de Google Books."""
    books = data.get("items") if isinstance(data, dict) else None
    if not isinstance(books, list):
        return []
    out = []
    for book in books:
        info = book.get("volumeInfo") if isinstance(book, dict) else None
        if not isinstance(info, dict) or not info.get("title"):
            continue
        identifiers = [entry for entry in info.get("industryIdentifiers") or [] if isinstance(entry, dict)]
        isbn13 = [entry.get("identifier") for entry in identifiers if entry.get("type") == "ISBN_13"]
        isbn = _isbn(isbn13 or [entry.get("identifier") for entry in identifiers])
        out.append(_book_item(str(info["title"]).strip(), ", ".join(info.get("authors") or []),
                              ", ".join(info.get("categories") or []),
                              _format_date(info.get("publishedDate")), isbn,
                              _clean_desc(info.get("description")), "Google Books"))
    return out


def _failure(source, error, key=""):
    """Por qué no contestó una fuente, en palabras del usuario."""
    code = getattr(error, "code", None)
    if code == 429:
        why = ("demasiadas peticiones: sin clave, la cuota que comparte todo el mundo se agota a diario. Pon tu "
               "clave gratuita de Google Books en Opciones → Internet" if source == "Google Books" and not key
               else "demasiadas peticiones; prueba más tarde")
    elif code in (400, 403) and source == "Google Books" and key:
        why = "rechazó la clave de API de Opciones → Internet"
    else:
        why = str(getattr(error, "reason", "") or error)
    return f"{source}: {why}."


def lookup_books(query, google_key=""):
    """Consulta ambas fuentes en paralelo y conserva la sinopsis de Google Books al coincidir ISBN.
    Devuelve (resultados, avisos): una fuente caída no impide ver la otra, pero se cuenta."""
    google = {"q": query, "maxResults": 10, **({"key": google_key} if google_key else {})}
    urls = (
        "https://openlibrary.org/search.json?" + urllib.parse.urlencode({
            "q": query, "limit": 10,
            "fields": "title,author_name,first_publish_year,isbn,subject"}),
        "https://www.googleapis.com/books/v1/volumes?" + urllib.parse.urlencode(google),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_get_json, url) for url in urls]
        results = []
        errors = []
        for future, parser, source in zip(futures, (_parse_openlibrary, _parse_googlebooks),
                                          ("Open Library", "Google Books")):
            try:
                results.append(parser(future.result()))
            except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException) as error:
                results.append([])
                errors.append(_failure(source, error, google_key))
    if len(errors) == 2:
        raise convert.BookError("No se pudo consultar Open Library ni Google Books.\n\n" + "\n".join(errors))
    seen = set()
    out = []
    for item in results[1] + results[0]:  # Google Books primero: trae sinopsis
        # Con ISBN, solo se repite el mismo ISBN (otra edición no); sin él, el mismo título y autor
        work = (item["title"].casefold(), item["author"].casefold())
        if (item["isbn"] or work) in seen:
            continue
        seen |= {item["isbn"], work} - {""}
        out.append(item)
    return out, errors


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
