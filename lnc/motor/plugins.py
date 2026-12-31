"""Complementos: programas aparte que añaden un OCR, un traductor, un análisis, un formato de salida o una herramienta. Cada uno es una
carpeta con su complemento.json en los datos de la aplicación, y solo se ejecuta si la persona lo activó tal como está.

Se le habla con dos archivos JSON, la petición y la respuesta, en un proceso suyo: si falla o se cuelga, la aplicación sigue. Eso lo separa
de los fallos, no de la maldad: corre con los permisos de la persona (docs/complementos.md)."""
import contextlib
import dataclasses
import datetime
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath

from lnc import ROOT
from lnc.motor.convert.model import BookError
from lnc.motor.convert.storage import partial_path
from lnc.util import sidefiles, system
from lnc.util.pluginhost import HOST
from lnc.util.system import disk_reason

LOG = logging.getLogger("complementos")
# Tipo -> versión de su contrato. Sube cuando una petición o una respuesta deja de valer para los complementos de antes
CONTRACTS = {"ocr": 1, "translate": 1, "analyse": 1, "export": 1, "tool": 1}
KINDS = {"ocr": "Lector de escaneos (OCR)", "translate": "Traductor", "analyse": "Análisis", "export": "Formato de salida",
         "tool": "Herramienta de texto"}
SOURCES = ("docx", "epub", "html")
MANIFEST, EXT = "complemento.json", ".lncomp"
FAILS = 3  # fallos seguidos tras los que se desactiva solo
LARGEST, MANY = 600 * 2 ** 20, 5000  # lo que puede ocupar uno desempaquetado y sus archivos
ANSWER = 64 * 2 ** 20
_STATE_LOCK = threading.Lock()


class PluginError(BookError):
    """Lo que pasó con un complemento, dicho para la persona."""


@dataclasses.dataclass(frozen=True)
class Plugin:
    """wrong: por qué no se puede usar con esta versión; on: activado y sin cambios desde entonces."""
    id: str
    folder: Path
    name: str
    version: str
    kind: str
    run: str
    description: str = ""
    author: str = ""
    license: str = ""
    network: bool = False
    timeout: int = 120
    formats: tuple = ()  # de «export»: ((".odt", "OpenDocument"), …)
    source: str = "docx"  # de «export»: lo que recibe
    wrong: str = ""
    on: bool = False
    changed: bool = False
    fails: int = 0
    last: str = ""


def base():
    return sidefiles.SETTINGS.parent / "complementos"


def _state_path():
    return sidefiles.SETTINGS.parent / "complementos.json"


def _states():
    try:
        saved = json.loads(_state_path().read_text(encoding="utf-8"))
        return {k: v for k, v in saved.items() if isinstance(v, dict)} if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep(plugin_id, **changes):
    with _STATE_LOCK:
        states = _states()
        states[plugin_id] = states.get(plugin_id, {}) | changes
        with contextlib.suppress(OSError):
            _state_path().parent.mkdir(parents=True, exist_ok=True)
            sidefiles.write_json(_state_path(), states)


def _signature(folder):
    """Sus archivos como están: si cambian después de activarlo, hay que volver a activarlo."""
    return sorted([p.relative_to(folder).as_posix(), (info := p.stat()).st_size, info.st_mtime_ns]
                  for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def read_manifest(folder):
    """El Plugin de una carpeta. PluginError si su complemento.json no se entiende."""
    folder = Path(folder)
    try:
        data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        name = str(data["name"]).strip()[:80]
        plugin_id, kind, run = str(data["id"]), str(data["kind"]), str(data["run"])
        formats = tuple((str(f["ext"]).lower(), str(f["name"])[:60]) for f in data.get("formats") or ())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise PluginError(f"«{folder.name}» no tiene un {MANIFEST} válido.") from None
    target = PurePosixPath(run)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,39}", plugin_id) or not name:
        raise PluginError("Su identificador solo puede llevar minúsculas, números y guiones.")
    if target.is_absolute() or ".." in target.parts or ":" in run or "\\" in run or not (folder / run).is_file():
        raise PluginError(f"No se encuentra lo que ejecuta: «{run}».")
    wrong, contract = "", data.get("contract")
    if kind not in CONTRACTS:
        wrong = f"Es de un tipo que esta versión no conoce: «{kind[:40]}»."
    elif contract != CONTRACTS[kind]:
        wrong = (f"Está hecho para la versión {contract} del contrato «{KINDS[kind]}» y esta aplicación usa la {CONTRACTS[kind]}: "
                 "busca una versión compatible.")
    elif kind == "export" and (not formats or not all(re.fullmatch(r"\.[a-z0-9]{1,8}", ext) for ext, _ in formats)):
        wrong = "No dice bien qué formatos escribe."
    timeout = data.get("timeout")
    return Plugin(plugin_id, folder, name, str(data.get("version") or "")[:20], kind, run, str(data.get("description") or "")[:500],
                  str(data.get("author") or "")[:100], str(data.get("license") or "")[:60], data.get("network") is True,
                  timeout if type(timeout) is int and 1 <= timeout <= 3600 else 120, formats,
                  data.get("source") if data.get("source") in SOURCES else "docx", wrong)


def installed():
    """[Plugin] de los que hay, con su estado."""
    out, states = [], _states()
    for folder in sorted(base().iterdir()) if base().is_dir() else ():
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        state = states.get(folder.name, {})
        try:
            plugin = read_manifest(folder)
            if plugin.id != folder.name:
                raise PluginError("Su identificador no es el de su carpeta.")
        except PluginError as e:
            plugin = Plugin(folder.name, folder, folder.name, "", "", "", wrong=str(e))
        same = state.get("files") == _signature(folder)
        on = state.get("on") is True and not plugin.wrong
        out.append(dataclasses.replace(plugin, on=on and same, changed=on and not same, last=str(state.get("last") or ""),
                                       fails=state.get("fails") if type(state.get("fails")) is int else 0))
    return out


def active(kind):
    return [p for p in installed() if p.on and p.kind == kind]


def find(plugin_id):
    """El Plugin activado con ese id. PluginError si no está o no se puede usar."""
    plugin = next((p for p in installed() if p.id == plugin_id), None)
    if plugin is None:
        raise PluginError(f"El complemento «{plugin_id}» no está instalado en este equipo.")
    if not plugin.on:
        raise PluginError(f"El complemento «{plugin.name}» no está activado: míralo en «Complementos…».")
    return plugin


def activate(plugin_id, on=True):
    plugin = next((p for p in installed() if p.id == plugin_id), None)
    if plugin is None or on and plugin.wrong:
        raise PluginError(plugin.wrong if plugin else "Ese complemento ya no está.")
    _keep(plugin_id, on=on, files=_signature(plugin.folder) if on else None, fails=0, **({"last": ""} if on else {}))
    LOG.info("Complemento «%s» %s", plugin.name, "activado" if on else "desactivado")


def install(source):
    """Copia un complemento, desde su carpeta o su archivo .lncomp (un .zip), a los datos de la aplicación. Queda sin activar. Devuelve su
    Plugin."""
    source = Path(source)
    base().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".nuevo-", dir=base()) as temp:
        fresh = Path(temp) / "x"
        if source.is_dir():
            files = [p for p in source.rglob("*") if p.is_file()]
            if len(files) > MANY or sum(p.stat().st_size for p in files) > LARGEST:
                raise PluginError("Es demasiado grande para un complemento.")
            shutil.copytree(source, fresh, ignore=shutil.ignore_patterns("__pycache__", ".git"))
        else:
            fresh.mkdir()
            try:
                with zipfile.ZipFile(source) as z:
                    entries = [i for i in z.infolist() if not i.is_dir()]
                    if len(entries) > MANY or sum(i.file_size for i in entries) > LARGEST:
                        raise PluginError("Es demasiado grande para un complemento.")
                    for info in entries:
                        name = PurePosixPath(info.filename.replace("\\", "/"))
                        if name.is_absolute() or ".." in name.parts or ":" in info.filename or info.external_attr >> 28 == 0xA:
                            raise PluginError("El archivo lleva rutas que se salen de su carpeta: no se instala.")
                    z.extractall(fresh)
            except (zipfile.BadZipFile, RuntimeError, OSError) as e:
                raise PluginError(f"No se pudo leer «{source.name}»: está dañado o no es un complemento.") from e
            inside = list(fresh.iterdir())
            if len(inside) == 1 and inside[0].is_dir():  # comprimido con su carpeta
                fresh = inside[0]
        plugin = read_manifest(fresh)
        target, old = base() / plugin.id, Path(temp) / "viejo"
        try:
            if target.exists():
                os.replace(target, old)
            os.replace(fresh, target)
        except OSError as e:
            if old.exists() and not target.exists():
                os.replace(old, target)
            raise PluginError(f"No se pudo copiar el complemento: {disk_reason(e)}. Si está trabajando, espera a que acabe.") from e
        _keep(plugin.id, on=False, files=None, fails=0, last="")
        return dataclasses.replace(plugin, folder=target)


def remove(plugin_id):
    folder = base() / plugin_id
    if folder.parent == base() and folder.is_dir():
        shutil.rmtree(folder)
    with _STATE_LOCK:
        states = _states()
        states.pop(plugin_id, None)
        sidefiles.write_json(_state_path(), states)


def _command(plugin, request, response, log):
    script = str(plugin.folder / plugin.run)
    if not script.lower().endswith(".py"):
        return [script, request, response]
    me = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(ROOT / "main.py")]
    return [*me, HOST, script, request, response, log]


def _stop(proc):
    if proc.poll() is None:
        system.kill_tree(proc.pid, 20)
    if proc.poll() is None:
        with contextlib.suppress(OSError):
            proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(5)


def call(plugin, request, work=None, cancelled=lambda: False):
    """La respuesta de un complemento a una petición (un dict). work: la carpeta donde puede escribir. PluginError si falla, tarda de más o
    contesta algo que no se entiende; a los tres fallos seguidos se desactiva."""
    if not plugin.on:
        raise PluginError(f"El complemento «{plugin.name}» no está activado: míralo en «Complementos…».")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="lnepub-complemento-", ignore_cleanup_errors=True) as temp:
        ask, answer, log = (str(Path(temp) / name) for name in ("peticion.json", "respuesta.json", "salida.log"))
        Path(ask).write_text(json.dumps({"contract": CONTRACTS[plugin.kind], "kind": plugin.kind, "work": str(work or temp)} | request,
                                        ensure_ascii=False), encoding="utf-8")
        # Sin las claves que otros programas dejan en el entorno
        env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL", k, re.I)}
        try:
            with open(log, "ab") as out:
                proc = subprocess.Popen(_command(plugin, ask, answer, log), cwd=plugin.folder, env=env | {"PYTHONDONTWRITEBYTECODE": "1"},
                                        stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            _failed(plugin, f"No se pudo ejecutar: {disk_reason(e)}")
        try:
            while proc.poll() is None:
                if cancelled():
                    raise PluginError("Cancelado.")
                if time.monotonic() - started > plugin.timeout:
                    _stop(proc)
                    _failed(plugin, f"No contestó en {plugin.timeout} s y se cerró.")
                time.sleep(0.03)
        finally:
            _stop(proc)
        said = ""
        with contextlib.suppress(OSError):
            said = Path(log).read_text(encoding="utf-8", errors="replace")[-4000:].strip()
        if proc.returncode:
            _failed(plugin, f"Se cerró con el error {proc.returncode}: {said.splitlines()[-1][:300] if said else 'sin más detalle'}", said)
        try:
            if os.path.getsize(answer) > ANSWER:
                raise ValueError
            found = json.loads(Path(answer).read_text(encoding="utf-8"))
            if not isinstance(found, dict):
                raise ValueError
        except (OSError, ValueError):
            _failed(plugin, "No dio una respuesta que se entienda.", said)
    if plugin.fails or plugin.last:
        _keep(plugin.id, fails=0, last="")
    LOG.info("Complemento «%s»: %.1f s", plugin.name, time.monotonic() - started)
    if found.get("error"):  # lo dice él: le falta algo, pero funciona
        raise PluginError(f"{plugin.name}: {str(found['error'])[:500]}")
    return found


def _failed(plugin, why, said=""):
    """Apunta el fallo y lo lanza."""
    fails = next((p.fails for p in installed() if p.id == plugin.id), plugin.fails) + 1
    when = datetime.datetime.now().isoformat(" ", "seconds")
    _keep(plugin.id, fails=fails, last=f"{when} · {why}\n{said}".strip(), **({"on": False} if fails >= FAILS else {}))
    LOG.warning("Complemento «%s»: %s\n%s", plugin.name, why, said)
    raise PluginError(f"El complemento «{plugin.name}» falló. {why}" + (
        f" Se ha desactivado tras {FAILS} fallos seguidos." if fails >= FAILS else ""))


def _malformed(plugin):
    _failed(plugin, "Su respuesta no cumple el contrato.")


def probe(plugin):
    """La prueba que todo complemento sabe contestar. Lo que dice de sí mismo."""
    return str(call(plugin, {"probe": True}).get("message") or "Funciona.")[:500]


# Lo que pide cada contrato
def read_image(plugin_id, image, langs, vertical):
    """[(caja en píxeles, texto, confianza o None)] de una imagen (PIL)."""
    plugin = find(plugin_id)
    with tempfile.TemporaryDirectory(prefix="lnepub-ocr-", ignore_cleanup_errors=True) as temp:
        path = Path(temp) / "hoja.png"
        image.save(path)
        found = call(plugin, {"image": str(path), "langs": list(langs), "vertical": bool(vertical)})
    out = []
    try:
        for line in found["lines"]:
            x0, y0, x1, y1 = (float(v) for v in line["box"])
            sure, text = line.get("sure"), " ".join(str(line["text"]).split())
            box = [max(0, x0), max(0, y0), min(image.width, x1), min(image.height, y1)]
            if text and box[0] < box[2] and box[1] < box[3]:  # fuera de la hoja o NaN: no
                out.append((box, text, min(1.0, max(0.0, float(sure))) if type(sure) in (int, float) else None))
    except (KeyError, TypeError, ValueError):
        _malformed(plugin)
    return out


def translate(plugin_id, texts, src, dst):
    """([una traducción por texto], idioma del original)."""
    plugin = find(plugin_id)
    found = call(plugin, {"texts": list(texts), "src": src, "dst": dst})
    out = found.get("texts")
    if not isinstance(out, list) or len(out) != len(texts) or not all(isinstance(t, str) for t in out):
        _malformed(plugin)
    return out, found["src"] if isinstance(found.get("src"), str) else src


def _document(lines, meta):
    return {"document": meta | {"paragraphs": [dict(zip(("id", "kind", "page", "text"), line)) for line in lines]}}


def analyse(plugin_id, lines, meta):
    """[{"id", "title", "problem", "solution", "level"}] de un libro. lines: [(número, tipo, página, texto)]."""
    plugin, known = find(plugin_id), {line[0] for line in lines}
    found = call(plugin, _document(lines, meta)).get("issues")
    if not isinstance(found, list):
        _malformed(plugin)
    levels = ("Grave", "Revisar", "Menor")
    return [{"id": i["id"], "level": i.get("level") if i.get("level") in levels else "Revisar"}
            | {k: " ".join(str(i.get(k) or "").split())[:500] for k in ("title", "problem", "solution")}
            for i in found[:5000] if isinstance(i, dict) and type(i.get("id")) is int and i["id"] in known]


def change(plugin_id, lines, meta):
    """[(número, texto nuevo)] de los párrafos que la herramienta cambiaría."""
    plugin, texts = find(plugin_id), {line[0]: line[3] for line in lines}
    found = call(plugin, _document(lines, meta)).get("changes")
    if not isinstance(found, list):
        _malformed(plugin)
    # un salto de línea partiría el párrafo, y uno vacío lo borraría
    new = [(c["id"], " ".join(c["text"].split())) for c in found if isinstance(c, dict) and type(c.get("id")) is int
           and isinstance(c.get("text"), str)]
    return list({k: (k, text) for k, text in new if text and k in texts and text != " ".join(texts[k].split())}.values())


def export(plugin_id, source, out, ext):
    """Convierte source (en el formato que pide) y deja el resultado en out. Devuelve sus avisos."""
    plugin = find(plugin_id)
    with tempfile.TemporaryDirectory(prefix="lnepub-salida-", ignore_cleanup_errors=True) as temp:
        made = Path(temp) / f"salida{ext}"
        found = call(plugin, {"source": str(source), "out": str(made), "ext": ext}, temp)
        if not made.is_file() or not made.stat().st_size:
            _failed(plugin, "No escribió el archivo.")
        partial = Path(partial_path(out))  # como write_epub: el de antes sigue hasta que el nuevo está entero
        shutil.copyfile(made, partial)
        os.replace(partial, out)
    notes = found.get("notes")
    return [str(n)[:300] for n in notes[:20]] if isinstance(notes, list) else []
