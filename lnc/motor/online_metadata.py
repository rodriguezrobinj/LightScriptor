"""Búsqueda de metadatos en línea y traducción rápida de la sinopsis."""

import calendar
import contextlib
import hashlib
import html
import http.client
import json
import os
import re
import time
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor

from lnc.motor import convert, translate
from lnc.motor.series import volume_number
from lnc.util import sidefiles

RANOBEDB_API = "https://ranobedb.org/api/v0"
_VOLUME = re.compile(r"\b(?:vol(?:ume[n]?)?\.?|tomo)\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)", re.I)
KEEP = 24 * 3600  # segundos que se recuerda una respuesta: repetir la búsqueda no gasta la cuota del catálogo


def _get_json(url, timeout=15):
    """La respuesta de un catálogo, recordada un día en la carpeta de datos. Un fallo o algo que no es una ficha no se
    recuerda, y la clave del usuario no entra ni en el nombre del archivo."""
    folder = sidefiles.data_dir() / "catálogos"
    public = re.sub(r"(?<=[?&])key=[^&]*", "", url)
    kept = folder / f"{hashlib.sha256(public.encode('utf-8')).hexdigest()[:32]}.json"
    with contextlib.suppress(OSError, ValueError):
        if 0 <= time.time() - kept.stat().st_mtime < KEEP:
            return json.loads(kept.read_text(encoding="utf-8"))
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "LightScriptor"})
    with urllib.request.urlopen(req, timeout=timeout) as reply:
        data = json.load(reply)
    if not (isinstance(data, dict) and {"book", "books", "docs", "items", "totalItems"} & set(data)
            and all(isinstance(data.get(name, []), list) for name in ("books", "docs", "items"))):
        raise ValueError("no es una ficha")
    key, text = re.search(r"[?&]key=([^&]+)", url), json.dumps(data, ensure_ascii=False)
    if key and key[1] in text:  # el catálogo la repite en su respuesta: no se deja escrita en el disco
        return data
    with contextlib.suppress(OSError):  # sin sitio en el disco, solo se vuelve a preguntar
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            if re.fullmatch(r"[0-9a-f]{32}\.(json|tmp)", old.name) and not 0 <= time.time() - old.stat().st_mtime < KEEP:
                old.unlink(missing_ok=True)
        part = folder / f"{uuid.uuid4().hex}.tmp"
        part.write_text(text, encoding="utf-8")
        os.replace(part, kept)
    return data


def _clean_desc(text):
    text = re.sub(r"<br\s*/?>", "\n", str(text or ""), flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _format_date(raw):
    """La fecha con la precisión que trae la ficha: AAAA, AAAA-MM o AAAA-MM-DD ("" si no es una fecha). Lo que no existe se
    quita y queda lo de delante: RanobeDB escribe 20240999 cuando no sabe el día y 99999999 cuando no sabe nada."""
    text = str(raw or "").strip()
    found = (re.match(r"(\d{4})(\d\d)(\d\d)(?!\d)", text)
             or re.match(r"(\d{4})(?!\d)(?:-(\d\d?)(?!\d)(?:-(\d\d?)(?!\d))?)?", text))
    if not found or not 1000 <= int(found[1]) < 9999:
        return ""
    year, month, day = int(found[1]), int(found[2] or 0), int(found[3] or 0)
    if not 1 <= month <= 12:
        return f"{year}"
    return f"{year}-{month:02}" + (f"-{day:02}" if 1 <= day <= calendar.monthrange(year, month)[1] else "")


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
        releases = [((r.get("lang") != b.get("lang"), r.get("format") != "print"), r["isbn13"])
                    for r in b.get("releases") or () if isinstance(r, dict) and r.get("isbn13")]
        best = min((rank for rank, _ in releases), default=None)  # dos igual de buenas: no se sabe cuál es la del libro
        isbn = _valid_isbn(b.get("isbn")) or _isbn(number for rank, number in releases if rank == best)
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
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
        return None
    return detail if isinstance(detail, dict) else None


def lookup_ranobedb(series, volume=""):
    """Busca metadatos por volumen en RanobeDB (API pública, sin clave). Corre en el proceso de trabajo."""
    query = f"{series} {volume}".strip() if volume else series.strip()
    url = f"{RANOBEDB_API}/books?{urllib.parse.urlencode({'q': query, 'limit': 12})}"
    try:
        data = _get_json(url, timeout=15)
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise convert.BookError("No se pudo consultar " + _failure("RanobeDB", e)) from e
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


def _valid_isbn(value):
    """El ISBN de 10 o 13 cifras sin guiones, o "" si no lo es: su última cifra (o X) comprueba las demás."""
    number = re.sub(r"[\s\u2010-\u2015-]", "", str(value or "")).upper()
    if re.fullmatch(r"97[89][0-9]{10}", number):
        rest = sum(int(c) * (3 if n % 2 else 1) for n, c in enumerate(number)) % 10
    elif re.fullmatch(r"[0-9]{9}[0-9X]", number):
        rest = sum((10 - n) * (10 if c == "X" else int(c)) for n, c in enumerate(number)) % 11
    else:
        return ""
    return "" if rest else number


def _isbn(values):
    """El ISBN de una ficha si todos los suyos son del mismo libro, el de 13 cifras antes que el de 10. Con los de varias
    ediciones (Open Library junta todas las de la obra) no se sabe cuál es: ""."""
    books = {}
    for number in sorted(filter(None, map(_valid_isbn, values)), key=len):
        books[number[:12] if len(number) == 13 else "978" + number[:9]] = number  # el de 13 pisa al de 10
    return next(iter(books.values())) if len(books) == 1 else ""


def _book_item(title, author, subjects, date, isbn, description, source):
    return {
        "name": title + (f" ({date[:4]})" if date else "") + (f" · {author}" if author else ""),
        "title": title, "author": author, "illustrator": "", "original_title": "",
        "romaji_title": "", "author_native": "", "illustrator_native": "",
        "subjects": subjects, "date": date, "isbn": isbn, "description": description,
        "characters": [], "source": source,
    }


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
                              _isbn(book.get("isbn") or []), "", "Open Library"))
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
        # Los demás tipos (OTHER, ISSN) son números de un catálogo: uno salía como ISBN del libro
        isbn = _isbn(entry.get("identifier") for entry in identifiers if entry.get("type") in ("ISBN_10", "ISBN_13"))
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
    elif isinstance(error, (ValueError, http.client.HTTPException)):
        why = "contestó algo que no se entiende; prueba más tarde"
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


def synopsis_engine(prefs):
    """(motor, clave, modelo, dirección) con que se traduciría la sinopsis: el elegido en Traducir, o Google gratis si le falta la clave."""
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
    return engine, api_key, model, base


def translate_synopsis_text(text, prefs, dst="es"):
    """Traduce una sinopsis párrafo a párrafo con synopsis_engine. Devuelve (traducción, motor usado): la ventana avisa si no fue el elegido."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", str(text or "").strip()) if p.strip()]
    if not paragraphs:
        return "", ""
    engine, api_key, model, base = synopsis_engine(prefs)
    try:
        translated = translate.translate(engine, paragraphs, "auto", dst, api_key=api_key, model=model, base=base)
    except translate.TranslateError as e:
        raise convert.BookError(str(e)) from e
    return "\n\n".join(translated), engine
