"""Revisión de gramática con LanguageTool: el servidor local (descargado una vez, corre con Java) o uno remoto
(languagetool.org, uno propio o Premium). Sin interfaz: la ventana llama a review en el proceso de trabajo y a
issues para el informe de calidad."""
import bisect
import contextlib
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from itertools import accumulate
from pathlib import Path
from typing import NamedTuple

from lnc.motor import convert
from lnc.motor.convert.markup import LINE_MARK, LITERAL_LT, NOTE_MARK, line_text, mark_text
from lnc.util import system

LT_VERSION = "6.6"
LT_URL = f"https://languagetool.org/download/LanguageTool-{LT_VERSION}.zip"
LT_SHA256 = "53600506b399bb5ffe1e4c8dec794fd378212f14aaf38ccef9b6f89314d11631"
LT_SIZE = "250 MB"
PUBLIC_URL = "https://api.languagetool.org"
PREMIUM_URL = "https://api.languagetoolplus.com"
# Lo que ya revisa la app (Hunspell, «Signo sin pareja», la limpieza tipográfica: rayas, espacios, «....») o lo
# que en las novelas es ruido, medido en Re Zero 1 y World Project 7: diálogos que empiezan con «…», «Ha-ha»,
# frases cortadas a propósito, la coma tras cada adverbio («Probablemente,») y mayúsculas en «battle royale»
DISABLED = ("MORFOLOGIK_RULE_ES", "WHITESPACE_RULE", "UNPAIRED_BRACKETS", "ES_UNPAIRED_BRACKETS",
            "ES_QUESTION_MARK", "ES_INITIAL_QUESTION_MARK", "UPPERCASE_SENTENCE_START", "ESPACIO_DESPUES_DE_PUNTO",
            "HA_A", "PRONOMBRE_SIN_VERBO", "COMMA_ADVERB", "WRONG_DASH", "INCORRECT_SPACES", "CUATRO_PUNTOS",
            "ES_MULTITOKEN_SPELLING_TWO", "MORFOLOGIK_RULE_EN_US", "MORFOLOGIK_RULE_EN_GB")
RULES_ID = LT_VERSION + ":" + ",".join(DISABLED)  # si cambia, lo revisado antes no vale
STYLE = {"PUNCTUATION", "STYLE", "TYPOGRAPHY", "REDUNDANCY", "CASING"}  # sugerencias, no faltas
KINDS = [("grammar", "Gramática", "Revisar"), ("grammar-style", "Estilo y puntuación", "Menor")]
LIMITS = {"local": 50_000, "custom": 50_000, "public": 18_000, "premium": 50_000}  # letras por petición
ENGINES = {"local": "En este equipo (descarga LanguageTool, necesita Java)",
           "public": "languagetool.org, gratis (el texto sale del equipo)",
           "custom": "Servidor propio", "premium": "LanguageTool Premium"}
INCOMPLETE = ("LanguageTool dio una respuesta incompleta: ese texto sigue sin revisar y lo anterior ya está guardado. "
              "Vuelve a pulsar «Revisar gramática»; si se repite, comprueba el servidor en Opciones → Ortografía.")
SKIPPED = re.compile(NOTE_MARK.pattern + "|\ufffc")
SENTENCE_END = re.compile(r"[.!?…][»”\"')\]]*\s+")


class GrammarError(convert.BookError):
    """LanguageTool no pudo revisar y el porqué, en español: no es un fallo de la app."""


def key(text):
    """Cómo se recuerda un párrafo revisado: al editarlo cambia y pierde sus avisos hasta otra revisión."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


class Reviewed(NamedTuple):
    """Lo que hizo review, en párrafos: revisados, sus fallos, los que no caben en una petición ni partidos, los
    revisados con algún fallo y los que LanguageTool no acabó (se piden otra vez en la próxima revisión)."""
    checked: int = 0
    matches: int = 0
    skipped: int = 0
    flagged: int = 0
    pending: int = 0


def profile(engine, base=""):
    """De qué servidor son los avisos: otro puede tener otras reglas. El local cambia de puerto en cada sesión y es el
    mismo; del propio se guarda solo un resumen, porque su dirección puede llevar una clave."""
    return engine if engine != "custom" else f"custom:{key(base.strip().rstrip('/').lower())}"


def _units(text):
    """Largo en unidades UTF-16: las posiciones de LanguageTool (Java) cuentan así, y un emoji ocupa dos."""
    return len(text.encode("utf-16-le")) // 2


def _positions(text):
    """{unidad UTF-16: índice de Python} de cada letra de text y de su final; la mitad de un emoji no está."""
    return {at: n for n, at in enumerate(accumulate((1 + (c > "\uffff") for c in text), initial=0))}


def pieces(text, limit):
    """Cómo partir un párrafo que no cabe en una petición: [(desde, inicio, fin, hasta)]. Se manda text[desde:hasta] y
    valen los fallos que empiezan en [inicio, fin): lo de alrededor es contexto, para que un fallo junto al corte se vea
    entero y salga una sola vez. Corta tras una frase o, si no cabe, entre palabras; [] si no hay por dónde."""
    if _units(text) <= limit:
        return [(0, 0, len(text), len(text))]
    at = list(accumulate((1 + (c > "\uffff") for c in text), initial=0))
    sentences, words = ([m.end() for m in cut.finditer(text)] for cut in (SENTENCE_END, re.compile(r"\s+")))

    def last(cuts, low, high):  # el último corte en (low, high]
        n = bisect.bisect_right(cuts, high)
        return cuts[n - 1] if n and cuts[n - 1] > low else None

    def first(cuts, low, high):
        n = bisect.bisect_left(cuts, low)
        return cuts[n] if n < len(cuts) and cuts[n] < high else None

    out, begin, margin = [], 0, limit // 8
    while begin < len(text):
        low = bisect.bisect_left(at, at[begin] - margin)
        since = next((c for c in (first(sentences, low, begin), first(words, low, begin)) if c is not None), begin)
        top = bisect.bisect_right(at, at[since] + limit) - 1
        if top >= len(text):
            out.append((since, begin, len(text), len(text)))
            break
        room = bisect.bisect_right(at, at[since] + limit - margin) - 1
        end = last(sentences, begin, room) or last(words, begin, room)
        if end is None:
            return []
        out.append((since, begin, end, last(sentences, end, top) or last(words, end, top) or end))
        begin = end
    return out


def batches(texts, limit):
    """[(primero, fin)] de los textos que caben juntos en una petición de limit letras."""
    out, start, size = [], 0, 0
    for n, text in enumerate(texts):
        length = _units(text)
        if n > start and size + 2 + length > limit:
            out.append((start, n))
            start, size = n, 0
        size += (2 if n > start else 0) + length
    if start < len(texts):
        out.append((start, len(texts)))
    return out


def _post(base, fields, tries=3):
    request = urllib.request.Request(base.rstrip("/") + "/v2/check", urllib.parse.urlencode(fields).encode("utf-8"),
                                     {"Accept": "application/json", "User-Agent": "LightScriptor"})
    for attempt in range(tries + 1):
        try:
            with urllib.request.urlopen(request, timeout=300) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504) and attempt < tries:  # languagetool.org: 20 peticiones por minuto
                asked = e.headers.get("Retry-After") or ""
                wait = float(asked) if re.fullmatch(r"[0-9]+(\.[0-9]+)?", asked) else 60 if e.code == 429 else 5
                if wait <= 120:  # si pide más, volver antes solo gasta otra negativa: se dice y lo revisado queda
                    time.sleep(wait)
                    continue
            if e.code in (401, 403):
                raise GrammarError("LanguageTool no aceptó el usuario o la clave: revísalos en Opciones → "
                                   "Ortografía.") from None
            if e.code == 429:
                raise GrammarError("LanguageTool pide esperar: se llegó al límite de peticiones. Lo revisado ya "
                                   "está guardado; vuelve a pulsar «Revisar gramática» en unos minutos.") from None
            detail = e.read()[:300].decode("utf-8", "replace").strip()
            raise GrammarError(f"LanguageTool respondió con un error ({e.code})." + (f"\n{detail}" if detail else "")) \
                from None
        except (OSError, ValueError, http.client.HTTPException) as e:  # la última: la respuesta llegó cortada
            raise GrammarError("No se pudo hablar con LanguageTool: comprueba la conexión a internet o la dirección "
                               "del servidor.") from e


def _matches(reply, units):
    """Los fallos de una respuesta a un texto de units unidades: [(inicio, largo, mensaje, sugerencias, regla,
    categoría)], en unidades UTF-16. Una respuesta a la que le falta algo no es «sin fallos»: GrammarError."""
    found = reply.get("matches") if isinstance(reply, dict) else None
    if not isinstance(found, list):
        raise GrammarError(INCOMPLETE)
    out = []
    for m in found:
        try:
            options, category = [r["value"] for r in m["replacements"]], m["rule"].get("category") or {}
            row = [m["offset"], m["length"], m["message"], options[:3], m["rule"]["id"], category.get("id", "")]
        except (KeyError, TypeError, AttributeError):
            raise GrammarError(INCOMPLETE) from None
        if not _sound(row) or row[0] + row[1] > units:
            raise GrammarError(INCOMPLETE)
        out.append(row)
    return out


def _sound(row):
    """row es un fallo entero: [inicio, largo, mensaje, sugerencias, regla, categoría]."""
    return (isinstance(row, list) and [type(value) for value in row] == [int, int, str, list, str, str]
            and min(row[:2]) >= 0 and all(isinstance(option, str) for option in row[3]))


def check(texts, base, lang, user="", api_key="", limit=50_000, progress=None, done=None, *, picky=False, post=None):
    """Los fallos de cada texto: [[inicio, largo, mensaje, sugerencias, regla, categoría]…], con índices de Python, o
    None si LanguageTool no acabó de revisarlo. done(primero, fin, fallos) recibe cada lote al acabarlo (para guardarlo
    ya); progress(hechos, total). post: otra forma de pedirlo (grammar_live)."""
    found = [[] for _ in texts]
    todo = batches(texts, limit)[::-1]
    while todo:
        first, end = todo.pop()
        chunk = texts[first:end]
        if len(chunk) == 1 and _units(chunk[0]) > limit:
            continue
        fields = {"text": "\n\n".join(chunk), "language": lang, "disabledRules": ",".join(DISABLED)}
        if picky:
            fields["level"] = "picky"
        if user and api_key:
            fields.update(username=user, apiKey=api_key)
        starts, at = [], 0
        for text in chunk:
            starts.append(at)
            at += _units(text) + 2
        reply = (post or _post)(base, fields)
        matches = _matches(reply, at - 2)
        warnings = reply.get("warnings")
        if isinstance(warnings, dict) and warnings.get("incompleteResults"):  # se le acabó el tiempo: con menos, acaba
            if len(chunk) > 1:
                half = (first + end) // 2
                todo += [(half, end), (first, half)]
                continue
            found[first] = None
        else:
            maps = {}
            for offset, length, *rest in matches:
                n = bisect.bisect_right(starts, offset) - 1
                local = offset - starts[n]
                if local + length > _units(chunk[n]):  # cruza al párrafo siguiente: no hay dónde ponerlo
                    continue
                if n not in maps:
                    maps[n] = _positions(chunk[n])
                a, b = maps[n].get(local), maps[n].get(local + length)
                if a is None or b is None:  # la mitad de un emoji: sus posiciones no son de este texto
                    raise GrammarError(INCOMPLETE)
                found[first + n].append([a, b - a, *rest])
        if done:
            done(first, end, found[first:end])
        if progress:
            progress(end, len(texts))
    return found


def _replace_visible(line, start, wrong, replacement):
    """Cambia un solo nodo de texto para conservar las etiquetas y sus atributos."""
    raw = visible = 0
    gaps = [(m.start(), m.end(), len(mark_text(m[0]))) for m in LINE_MARK.finditer(line)] + [(len(line), len(line), 0)]
    for end, next_raw, seen in gaps:
        at = raw + start - visible
        stop = at + len(wrong)
        if raw <= at and stop <= end and line[at:stop] == wrong:
            fixed, seen = line[:at] + LITERAL_LT.sub("&lt;", replacement) + line[stop:], line_text(line)
            # «<smal>» arreglado como «<small>» pasaba a ser una etiqueta y desaparecía
            return fixed if line_text(fixed) == seen[:start] + replacement + seen[start + len(wrong):] else None
        visible += end - raw + seen
        raw = next_raw
    return None


def without_notes(shown, keep=False):
    """(texto que se revisa, posición en shown de cada letra): el párrafo como lo enseña el editor, sin sus notas ni los
    objetos (una ilustración, un icono), que no son parte de la frase. keep: con lo que dice la nota, sin «[Nota: » ni «]»."""
    gone = [m.span() for m in SKIPPED.finditer(shown)]
    if keep:  # como convert._plain, que es lo que guarda «Revisar gramática»
        gone = [cut for a, b in gone for cut in (((a, shown.index(":", a) + 2), (b - 1, b)) if b - a > 1 else ((a, b),))]
    kept = [n for n in range(len(shown)) if not any(a <= n < b for a, b in gone)] if gone else list(range(len(shown)))
    text = "".join(shown[n] for n in kept)
    lead = len(text) - len(text.lstrip())
    return text.strip(), kept[lead:lead + len(text.strip())]


def place_of(positions, start, length):
    """(inicio, fin) en el párrafo del editor de un fallo; None si una nota lo parte: cambiarlo se la llevaría."""
    if not length or start + length > len(positions) or positions[start + length - 1] - positions[start] != length - 1:
        return None
    return positions[start], positions[start] + length


def issues(blocks, found, *, variants=False, rules=None):
    """Avisos del informe para los párrafos de blocks ya revisados (found: {key(texto): fallos}). rules: las reglas propias y
    las excepciones (grammar_rules.Rules), que valen también para lo que no se ha revisado."""
    out = []
    for k, b in enumerate(blocks):
        if b.kind != "p" or not (found or rules):
            continue
        text = convert._plain(b).strip()
        matches = rules.apply(text, found.get(key(text))) if rules else found.get(key(text), ())
        # el trozo exacto, como el editor muestra el párrafo: si no coincide, todo el párrafo
        shown = convert.shown_text(b, k) if matches else ""
        said, positions = without_notes(shown, keep=True) if matches else ("", [])
        line = convert._line(b, k) if matches else ""
        for start, length, message, options, rule, category in matches:
            wrong = text[start:start + length]
            if not wrong:
                continue
            kind, name, level = KINDS[1] if category in STYLE else KINDS[0]
            head, tail = max(0, start - 50), start + length + 50
            dots = ("…" if head else "", "…" if tail < len(text) else "")
            before = dots[0] + text[head:tail].strip() + dots[1]
            at = place_of(positions, start, length) if said == text else None
            fixed = _replace_visible(line, at[0], wrong, options[0]) if options and at else None
            edit, after = (k, k + 1, fixed) if fixed is not None else None, ""
            if edit:
                after = dots[0] + (text[head:start] + options[0] + text[start + length:tail]).strip() + dots[1]
                solution = f"Cambiar «{wrong}» por «{options[0]}»."
            elif options:
                solution = f"Cambia «{wrong}» por «{options[0]}» con «Editar texto…» (tecla E)."
            else:
                solution = "Revisa la frase con «Editar texto…» (tecla E)."
            if len(options) > 1:
                solution += " Otras opciones: " + ", ".join(f"«{o}»" for o in options[1:]) + "."
            named = wrong if len(wrong) <= 40 else wrong[:39] + "…"
            issue = convert.Issue(kind, k, b.page, level, f"{name}: «{named}»", message or "LanguageTool lo marca.",
                                     solution, before, after, edit, text[max(0, start - 30):start + length + 30], at)
            if variants:
                choices = {}
                for option in options:
                    changed = _replace_visible(line, at[0], wrong, option) if at else None
                    if changed is not None:
                        choices[option] = (k, k + 1, changed)
                out.append((issue, rule, choices))
            else:
                out.append(issue)
    return out


def load(path, lang, profile=""):
    """{key: fallos} de la caché de path, vacía si es de otras reglas, otro idioma u otro servidor (sus avisos ya no
    valen). De una de antes, que no dice de qué servidor es, solo lo que tiene avisos: lo que daba por limpio pudo
    salir de una respuesta incompleta, y se vuelve a revisar."""
    data = next((d for d in _saved(path) if d.get("rules") == RULES_ID and d.get("lang") == lang
                 and d.get("profile", profile) == profile), None)
    if data is None:
        return {}
    found, old = data.get("found"), "profile" not in data
    if not isinstance(found, dict) or not (old or data["profile"] == profile):
        return {}
    return {k: rows for k, rows in found.items()
            if isinstance(rows, list) and (rows or not old) and all(map(_sound, rows))}


def _saved(path):
    """Lo revisado con cada idioma, servidor y reglas, lo último usado primero. El archivo guarda lo último como siempre
    (lo leen las versiones de antes) y lo demás en «otras»: cambiar de idioma o de motor y volver no lo pierde."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    others = data.get("otras") if isinstance(data, dict) else None
    return [d for d in (data, *(others if isinstance(others, list) else ())) if isinstance(d, dict)]


def merge(path, lang, profile, new):
    """Añade a la caché lo revisado mientras se escribía."""
    found = load(path, lang, profile)
    if any(found.get(k) != rows for k, rows in new.items()):
        _save(path, lang, profile, found | new)


def _save(path, lang, profile, found):
    """Escribe la caché de una vez: un corte a mitad no deja un JSON roto."""
    others = [{k: v for k, v in d.items() if k != "otras"} for d in _saved(path)
              if (d.get("rules"), d.get("lang"), d.get("profile", profile)) != (RULES_ID, lang, profile)][:4]
    tmp = Path(f"{path}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps({"rules": RULES_ID, "lang": lang, "profile": profile, "found": found, "otras": others},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise GrammarError(f"No se pudo guardar la revisión de gramática junto al libro ({Path(path).name}): "
                           "comprueba que la carpeta no es de solo lectura y que queda sitio.") from e


def review(path, base, texts, lang, user="", api_key="", limit=50_000, wait=0, log="", profile="", progress=None):
    """Revisa los textos que la caché de path aún no tiene y la guarda lote a lote: si se corta (sin red, el límite
    de languagetool.org), lo ya revisado queda. Los que no caben en una petición van por trozos (pieces), que se guardan
    igual; el párrafo cuenta como revisado cuando están todos. wait: segundos para que el servidor local arranque.
    Proceso de trabajo. Devuelve un Reviewed."""
    found = load(path, lang, profile)
    cuts = {t: pieces(t, limit) for t in dict.fromkeys(texts) if t.strip() and key(t) not in found}
    split = {text: cut for text, cut in cuts.items() if len(cut) > 1}
    todo = dict.fromkeys(text[a:d] for text, cut in cuts.items() for a, _, _, d in cut)
    todo = [text for text in todo if key(text) not in found]
    made = {}  # párrafo -> cuántos fallos

    def keep(first, end, results):
        for text, matches in zip(todo[first:end], results):
            if matches is not None:
                found[key(text)] = matches
                if text in cuts:
                    made[text] = len(matches)
        for text, cut in split.items():
            parts = [found.get(key(text[a:d])) for a, _, _, d in cut]
            if text not in made and None not in parts:
                found[key(text)] = [[a + m[0], *m[1:]] for (a, start, stop, _), rows in zip(cut, parts) for m in rows
                                    if start <= a + m[0] < stop]
                made[text] = len(found[key(text)])
        _save(path, lang, profile, found)

    if todo:
        if wait:
            ready(base, wait, log)
        check(todo, base, lang, user, api_key, limit, progress, keep, picky=profile.endswith(":picky"))
    elif split:  # se cerró tras el último trozo, antes de juntarlos
        keep(0, 0, [])
    skipped = sum(not cut for cut in cuts.values())
    return Reviewed(len(made), sum(made.values()), skipped, sum(map(bool, made.values())),
                    len(cuts) - skipped - len(made))


# --- servidor local

def folder(base):
    return Path(base) / f"LanguageTool-{LT_VERSION}"


def installed(base):
    return (folder(base) / "languagetool-server.jar").is_file()


def download(base, progress=None):
    """Descarga LanguageTool, lo compara con el oficial (Java ejecutaría lo que traiga) y lo pone en su sitio de
    una vez. Proceso de trabajo. Devuelve su carpeta."""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    part, digest = base / "languagetool.zip.part", hashlib.sha256()
    try:
        # Con el nombre de Python (Python-urllib), languagetool.org responde 403: la descarga fallaba al momento
        request = urllib.request.Request(LT_URL, headers={"User-Agent": "LightScriptor"})
        with urllib.request.urlopen(request, timeout=60) as reply, open(part, "wb") as f:
            total, got = int(reply.headers.get("Content-Length") or 0), 0
            while chunk := reply.read(1 << 20):
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                if progress and total:
                    progress(got, total)
    except urllib.error.HTTPError as e:  # el servidor respondió: no es la conexión
        part.unlink(missing_ok=True)
        raise GrammarError(f"El servidor de LanguageTool no dejó descargarlo (error {e.code}). Vuelve a probar más tarde.") from e
    except OSError as e:
        part.unlink(missing_ok=True)
        raise GrammarError("No se pudo descargar LanguageTool: comprueba la conexión a internet.") from e
    tmp = None
    try:
        if digest.hexdigest() != LT_SHA256:
            raise GrammarError("El LanguageTool descargado no coincide con el oficial: no se usa.")
        tmp = Path(tempfile.mkdtemp(prefix="lnepub-languagetool-", dir=base))
        with zipfile.ZipFile(part) as z:
            z.extractall(tmp)
        shutil.rmtree(folder(base), ignore_errors=True)  # uno a medias de antes
        os.replace(tmp / folder(base).name, folder(base))
    except (OSError, zipfile.BadZipFile) as e:
        raise GrammarError("No se pudo descomprimir LanguageTool: comprueba que queda sitio en el disco.") from e
    finally:
        part.unlink(missing_ok=True)
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    return str(folder(base))


def start(base, java):
    """Arranca el servidor local en un puerto libre, solo para este equipo. Devuelve (proceso, dirección, registro).
    Su salida va a un archivo: por una tubería sin leer, el servidor se pararía al llenarla."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log = Path(base) / "languagetool.log"
    with open(log, "wb") as out:
        proc = subprocess.Popen([java, "-cp", str(folder(base) / "languagetool-server.jar"),
                                 "org.languagetool.server.HTTPServer", "--port", str(port)],
                                cwd=folder(base), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return proc, f"http://127.0.0.1:{port}", str(log)


def stop(proc):
    """Cierra el servidor de start con sus procesos: el java del PATH de Oracle es un lanzador que abre otro, y al
    cerrar la ventana solo moría el lanzador (quedaba un Java de 1 GB por sesión)."""
    if proc.poll() is not None:
        return
    system.kill_tree(proc.pid, 20)
    if proc.poll() is None:  # taskkill no pudo (bloqueado en el equipo): al menos el proceso abierto aquí
        with contextlib.suppress(OSError):
            proc.terminate()


def _start_problem(log):
    """Por qué no arrancó el servidor, según su registro, o "" si no se ve ningún fallo."""
    try:
        text = Path(log).read_text(encoding="utf-8", errors="replace") if log else ""
    except OSError:
        return ""
    if "UnsupportedClassVersionError" in text:
        return "LanguageTool necesita Java 17 o posterior: actualízalo gratis desde java.com."
    lines = [line for line in text.splitlines() if "Exception" in line or line.startswith("Error")]
    return f"LanguageTool no pudo arrancar.\n{lines[0].strip()}" if lines else ""


def ready(base, seconds, log=""):
    """Espera a que el servidor responda; un fallo en su registro corta la espera al momento."""
    end = time.monotonic() + seconds
    while True:
        try:
            urllib.request.urlopen(base.rstrip("/") + "/v2/languages", timeout=5).close()
            return
        except OSError:
            pass
        problem = _start_problem(log)
        if problem:
            raise GrammarError(problem)
        if time.monotonic() > end:
            raise GrammarError("LanguageTool tarda demasiado en arrancar. Cierra otros programas y vuelve a probar.")
        time.sleep(0.3)
