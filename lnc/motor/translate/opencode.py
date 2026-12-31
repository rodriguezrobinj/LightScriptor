"""OpenCode 2 en modo no interactivo. Catálogos separados para la oferta gratuita y las cuentas del usuario."""
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time

from .extras import gate, is_cancelled
from .transport import TranslateCancelled, TranslateError, failure

FREE = re.compile(r"opencode/[a-z0-9][a-z0-9._-]*-free")
_LOCK = threading.Lock()
_catalog = {}
_retry = {}
PROVIDER = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9][A-Za-z0-9_./:+-]*")


def _allowed(model, configured):
    if configured:
        return PROVIDER.fullmatch(model) and model.partition("/")[0] not in ("opencode", "opencode-go")
    return FREE.fullmatch(model)


def _executable():
    path = shutil.which("opencode")
    if path:
        if os.name != "nt" or path.lower().endswith(".exe"):
            return path
        # npm instala un .cmd. Llamar al binario directamente permite pararlo sin dejar hijos.
        binary = Path(path).parent / "node_modules/@opencode/cli/bin/opencode.exe"
        if binary.is_file():
            return str(binary)
    raise failure("No se encontró OpenCode 2. Instala su CLI, comprueba «opencode --version» y reinicia LightScriptor.", "modelo")


def _check():
    if is_cancelled():
        raise TranslateCancelled("Traducción pausada.")


def _run(args, prompt="", timeout=180, configured=False):
    _check()
    exe = _executable()
    try:
        with tempfile.TemporaryDirectory(prefix="lnc-oc-", ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            env = os.environ.copy()
            if not configured:
                env = {k: v for k, v in env.items() if not k.upper().startswith("OPENCODE_")}
                for key in ("CONFIG", "DATA", "CACHE", "STATE"):
                    env[f"XDG_{key}_HOME"] = str(root / key.lower())
            env.update(OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_DEFAULT_PLUGINS="1", NO_COLOR="1")
            # La sesión temporal no debe tener herramientas ni heredar instrucciones del proyecto abierto.
            config = {"permissions": [{"action": "*", "resource": "*", "effect": "deny"}]}
            (root / "opencode.jsonc").write_text(json.dumps(config), encoding="utf-8")
            with subprocess.Popen([exe, *args, "--standalone"], cwd=root, env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
                message = prompt.encode("utf-8")
                end = time.monotonic() + timeout
                try:
                    while True:
                        _check()
                        if time.monotonic() >= end:
                            raise failure("OpenCode tardó demasiado en responder. Comprueba la conexión.", "red")
                        try:
                            output, _ = process.communicate(message, timeout=0.25)
                            break
                        except subprocess.TimeoutExpired:
                            message = None
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
                _check()
                return process.returncode, output.decode("utf-8", errors="replace")
    except OSError as exc:
        raise failure("No se pudo ejecutar OpenCode. Comprueba la instalación y la carpeta temporal.", "modelo") from exc


def models(configured=False):
    """Actualiza al buscar. Las traducciones reutilizan la lista unos minutos."""
    code, output = _run(["models"], timeout=45, configured=configured)
    found = sorted({line.strip() for line in output.splitlines() if _allowed(line.strip(), configured)})
    if code or not found:
        _catalog.pop(configured, None)
        what = "de tus proveedores" if configured else "gratuitos"
        raise failure(f"OpenCode no devolvió modelos {what}. Comprueba «opencode models --standalone» con la CLI 2.", "modelo")
    _catalog[configured] = tuple(found), time.monotonic() + 300
    return found


def _quota(when, provider):
    minutes = max(1, math.ceil((when - time.time()) / 60))
    exc = failure(f"Se alcanzó el límite de {provider}. Vuelve a intentarlo en {minutes} min.", "cuota", 429)
    exc.retry_at = when
    return exc


def _answer(code, output, provider):
    text, usage, finish = [], {}, ""
    try:
        for line in output.splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            kind, part = event["type"], event.get("part", {})
            if kind == "error":
                error = event["error"]
                if error.get("status") == 429 or error.get("type") == "provider.free-limit":
                    delay = error.get("retryAfterMs") or 60000
                    _retry[provider] = time.time() + max(1, int(delay) / 1000)
                    raise _quota(_retry[provider], provider)
                if error.get("status") in (400, 404):
                    raise failure("OpenCode rechazó el modelo. Pulsa «Buscar modelos» y comprueba la selección.", "modelo")
                raise failure("OpenCode rechazó la petición. Comprueba la conexión y la disponibilidad del modelo.", "red")
            if kind == "text":
                text.append(part["text"])
            if kind == "step_finish":
                finish = part.get("reason", "")
                tokens = part.get("tokens", {})
                usage = {"input_tokens": int(tokens.get("input", 0)), "output_tokens": int(tokens.get("output", 0))}
            if kind in ("tool_use", "tool_call"):
                raise failure("OpenCode intentó usar herramientas. Se descartó la respuesta.", "contenido")
        if not code and finish in ("stop", "length") and text:
            return {"content": "".join(text), "usage": usage, "finish": finish}
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        pass
    raise failure("Respuesta incompleta de OpenCode. Comprueba que la CLI sea de la versión 2.", "red")


def ask(name, model, messages, configured):
    """Un proceso por lote. Respeta el presupuesto y la pausa incluso si otros capítulos esperan turno."""
    if not _allowed(model, configured):
        raise failure("Elige un modelo válido para este motor con «Buscar modelos».", "modelo")
    door = gate()
    if door and getattr(door, "most_output", None) and door.budget.left("tokens") is not None:
        raise failure("OpenCode no admite un tope estricto de tokens. Usa un límite de peticiones.", "presupuesto")
    while not _LOCK.acquire(timeout=0.25):
        _check()
    try:
        _check()
        provider = model.partition("/")[0]
        if _retry.get(provider, 0) > time.time():
            raise _quota(_retry[provider], provider)
        catalog, until = _catalog.get(configured, ((), 0))
        if model not in (catalog if time.monotonic() < until and model in catalog else models(configured)):
            raise failure("Ese modelo ya no figura en OpenCode. Vuelve a buscar modelos.", "modelo")
        args = ["run", "--archived", "--title", "LightScriptor", "--format", "json", "--model", model]
        prompt = "Respond directly with JSON only. Do not use tools.\n\n" + "\n\n".join(filter(None, messages))
        ticket = door.enter(name, model, messages) if door else None
        try:
            data = _answer(*_run(args, prompt, configured=configured), provider)
        except TranslateError as exc:
            if door:
                door.leave(ticket, free=exc.kind == "cuota", error=exc.kind, fatal=exc.everywhere)
            raise
        if door:
            door.leave(ticket, data)
        return data
    finally:
        _LOCK.release()
