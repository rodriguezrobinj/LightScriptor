"""Traducción con sesiones de Antigravity, Claude Code y Codex. Sin claves en LightScriptor."""
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading

from .cli_process import _check, run
from .extras import gate
from .transport import POLICY_DETAIL, TranslateError, failure, policy_error, refusal

DEFAULT = "Predeterminado"
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/+\[\]-]{0,180}")
_LOCKS = {k: threading.Lock() for k in ("agy", "claude", "codex")}


def executable(tool):
    found = shutil.which(tool)
    if found:
        if os.name != "nt" or found.lower().endswith(".exe"):
            return found
        # En Windows npm pone un .cmd en PATH. Evitar el intérprete y poder parar el proceso real.
        modules = Path(found).parent / "node_modules"
        if tool == "claude":
            binary = modules / "@anthropic-ai/claude-code/bin/claude.exe"
            if binary.is_file():
                return str(binary)
        if tool == "codex":
            for root in (modules / "@openai/codex/node_modules", modules):
                for binary in root.glob("@openai/codex-win32-*/vendor/*-windows-msvc/bin/codex.exe"):
                    if binary.is_file():
                        return str(binary)
    raise failure(f"No se encontró {tool}. Instala su CLI, comprueba «{tool} --version» y reinicia LightScriptor.", "modelo")


def _invoke(name, tool, args, prompt="", timeout=180):
    exe = executable(tool)
    try:
        with tempfile.TemporaryDirectory(prefix="lnc-cli-", ignore_cleanup_errors=True) as root:
            env = dict(os.environ, NO_COLOR="1")
            return run(name, exe, args, root, env, prompt, timeout)
    except OSError as exc:
        raise failure(f"No se pudo iniciar {name}. Revisa la instalación y la carpeta temporal.", "modelo") from exc


def models(name, tool):
    executable(tool)
    if tool == "claude":
        return [DEFAULT, "sonnet", "opus", "haiku"]
    if tool == "codex":
        path = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "models_cache.json"
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))["models"]
            names = [r["slug"] for r in rows if r.get("visibility") == "list" and isinstance(r.get("slug"), str)]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            names = []
    else:
        code, output = _invoke(name, tool, ["models"], timeout=45)
        if code:
            raise failure("No se pudo consultar Antigravity. Comprueba «agy models» en la terminal.", "modelo")
        names = [line.split()[0] for line in output.splitlines() if line.strip() and "\t" in line]
    return [DEFAULT, *sorted({m for m in names if MODEL.fullmatch(m) and m != DEFAULT})]


def _command(tool, model, prompt):
    if not MODEL.fullmatch(model):
        raise failure("El identificador del modelo no es válido.", "modelo")
    select = [] if model == DEFAULT else ["--model", model]
    if tool == "claude":
        args = ["-p", "--output-format", "json", "--no-session-persistence", "--tools", "", "--strict-mcp-config",
                "--disable-slash-commands", "--permission-mode", "dontAsk", "--setting-sources", "",
                "--settings", '{"disableAllHooks":true}']
    elif tool == "codex":
        args = ["exec", "--ephemeral", "--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
                "--sandbox", "read-only", "--web-search", "disabled", "--no-subagents", "--disable", "shell_tool",
                "--disable", "unified_exec", "-c", "mcp_servers={}"]
        return [*args, *select, "-"], prompt
    else:
        deny = [f"{k}(*)" for k in ("read_file", "write_file", "read_url", "execute_url", "command", "unsandboxed", "mcp")]
        args = ["--input-format", "stream-json", "--output-format", "stream-json", "--disable-slash-commands",
                "--mode", "plan", "--no-server", "--settings", json.dumps({"permissions": {"deny": deny}})]
        prompt = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
    return [*args, *select], prompt


def _failed(name, reason):
    # Los diagnósticos de la CLI pueden repetir el texto del libro. Solo mostrar categorías conocidas.
    low = str(reason).lower()
    if POLICY_DETAIL.search(low):
        return policy_error(name)
    if any(s in low for s in ("429", "rate_limit", "rate limit", "usage limit", "quota", "resource_exhausted")):
        return failure(f"Se alcanzó el límite de {name}. Consulta tu cuota antes de reanudar.", "cuota")
    if any(s in low for s in ("401", "unauthorized", "not logged", "login", "sign in", "authentication")):
        return failure(f"Inicia sesión en {name} desde una terminal y vuelve a probar.", "clave")
    return failure(f"{name} no devolvió una traducción válida. Comprueba la versión, la sesión y el modelo en la terminal.", "modelo")


def _answer(name, tool, code, output):
    text, usage, complete, last_error = "", {}, False, ""
    try:
        if tool == "claude":
            value = json.loads(output)
            if value.get("is_error") or value.get("subtype") != "success":
                raise _failed(name, value.get("result", ""))
            text, usage, complete = value["result"], value.get("usage") or {}, True
        else:
            for line in output.splitlines():
                if not line.strip():
                    continue
                event = json.loads(line)
                kind = event.get("type") if tool == "codex" else event.get("event")
                if kind == "error" and tool == "codex":
                    # Codex también emite «error» al reconectar antes de terminar correctamente.
                    last_error = event.get("message", "")
                    continue
                if kind in ("turn.failed", "error"):
                    raise _failed(name, event.get("error") or event.get("message") or last_error)
                if tool == "codex" and kind == "item.completed":
                    item = event["item"]
                    if item["type"] == "agent_message":
                        text = item["text"]
                    elif item["type"] == "error" and item.get("severity") == "warning":
                        continue
                    elif item["type"] not in ("reasoning", "plan"):
                        raise _failed(name, "")
                elif tool == "codex" and kind == "turn.completed":
                    usage, complete = event.get("usage") or {}, True
                elif tool == "agy" and kind == "result":
                    result = event["result"]
                    if refusal(result) or POLICY_DETAIL.search(str(result.get("status", ""))):
                        raise policy_error(name)
                    if result["status"] != "SUCCESS":
                        raise _failed(name, result.get("error"))
                    text, usage, complete = result["response"], result.get("usage") or {}, True
                elif tool == "agy" and event.get("step_update", {}).get("step_type") == "tool":
                    raise _failed(name, "")
        if not code and complete and isinstance(text, str) and text.strip() and isinstance(usage, dict):
            return {"content": text, "usage": usage}
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    raise _failed(name, last_error)


def ask(name, tool, model, messages):
    door = gate()
    if door and getattr(door, "most_output", None):
        raise failure(f"{name} no puede garantizar topes de tokens o dinero. Usa un límite de peticiones.", "presupuesto")
    prompt = "Respond directly with JSON only. Do not use tools.\n\n" + "\n\n".join(filter(None, messages))
    args, prompt = _command(tool, model, prompt)
    lock = _LOCKS[tool]
    while not lock.acquire(timeout=0.25):
        _check()
    try:
        _check()
        ticket = door.enter(name, model, messages) if door else None
        try:
            result = _answer(name, tool, *_invoke(name, tool, args, prompt))
        except TranslateError as exc:
            if door:
                door.leave(ticket, error=exc.kind, fatal=exc.everywhere)
            raise
        blocked = refusal(result)
        if door:
            door.leave(ticket, result, fatal=blocked)
        if blocked:
            raise policy_error(name)
        return result
    finally:
        lock.release()
