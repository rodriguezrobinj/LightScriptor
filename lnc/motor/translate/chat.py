"""Una petición a una IA (OpenAI y compatibles, Claude) y la lectura de su respuesta en JSON."""
import json
import re

from . import cli, opencode, transport
from .engines import GATEWAY_TIP
from .extras import gate, report_usage
from .transport import TranslateError, _request


class _Mismatch(Exception):
    """La IA no devolvió un párrafo por cada uno de la entrada."""


class Reply(str):
    """El texto de la respuesta y por qué acabó: finish es "stop", "length" (cortada a medias) o "refused"."""
    finish = "stop"

    def __new__(cls, text, finish="stop"):
        out = super().__new__(cls, text)
        out.finish = finish
        return out


FINISH = {"length": "length", "max_tokens": "length", "model_context_window_exceeded": "length",
          "content_filter": "refused", "refusal": "refused", "safety": "refused", "recitation": "refused",
          "prohibited_content": "refused"}
# Una negativa escrita, sin JSON: volver a pedirlo en trozos solo gasta más
REFUSAL = re.compile(r"\b(?:can(?:no|['’])t|unable to|won['’]t) (?:\w+ )?(?:help|assist|comply|continue|translate|provide|"
                     r"process|fulfill)|\bno puedo (?:ayudar|traducir|continuar|procesar)", re.I)


def finish_of(reply):
    """Por qué acabó la respuesta. Una negativa sin JSON cuenta como tal aunque la API diga que acabó bien."""
    why = getattr(reply, "finish", "stop")
    return "refused" if why == "stop" and "{" not in reply and REFUSAL.search(reply) else why


def _strict(pairs):
    """Un objeto JSON con la misma clave dos veces no dice cuál vale: json.loads se quedaría con la última."""
    out = dict(pairs)
    if len(out) != len(pairs):
        raise _Mismatch()
    return out


def _json(reply):
    """El objeto JSON de la respuesta de la IA, que a veces lo envuelve en ```json … ``` o lo comenta."""
    try:
        data = json.loads(reply[reply.find("{"):reply.rfind("}") + 1], object_pairs_hook=_strict)
    except (ValueError, RecursionError):
        raise _Mismatch() from None
    if not isinstance(data, dict):
        raise _Mismatch()
    return data


PAIR = re.compile(r'"(\d+)"\s*:\s*("(?:[^"\\]|\\.)*")\s*(?=[,}])')


def _cut_short(reply):
    """Lo que llegó entero de una respuesta cortada a medias: {número: traducción}. El último, sin su coma, no vale."""
    return _strict([(m[1], json.loads(m[2], strict=False)) for m in PAIR.finditer(reply)])


def found_in(reply, count):
    """Las traducciones de la respuesta que se pueden asignar sin duda: {posición: texto}. {} si no se sabe cuál es cuál:
    un número que no se pidió, uno repetido, o faltan los últimos sin que la respuesta se cortara (juntó dos párrafos y
    los demás se corrieron)."""
    finish = finish_of(reply)
    try:
        data = _cut_short(reply) if finish == "length" else _json(reply)
    except (_Mismatch, ValueError):
        return {}
    wanted = {str(n + 1): n for n in range(count)}
    if set(data) - set(wanted):
        return {}
    if finish != "length" and count > 1 and str(count) not in data:
        return {}
    return {wanted[k]: t for k, t in data.items() if isinstance(t, str) and t.strip()}


def _parse(reply, count):
    """Las traducciones de la respuesta de la IA, en orden; _Mismatch si falta o sobra alguna."""
    found = found_in(reply, count)
    if len(found) != count:
        raise _Mismatch()
    return [found[n] for n in range(count)]


def _text(content):
    """El texto de la respuesta: una cadena o, en algunas pasarelas y en Claude, una lista de partes."""
    if isinstance(content, list):
        return "".join(part.get("text") or "" for part in content if isinstance(part, dict))
    return content or ""


_DROPPED = {}  # (URL, modelo) -> parámetros opcionales que esa API rechazó: no se le vuelven a mandar


def claude_body(model, system, cached, user, most):
    """Una petición como la quiere Claude, que no sigue el modo de OpenAI."""
    whole = [{"type": "text", "text": system},
             {"type": "text", "text": cached, "cache_control": {"type": "ephemeral"}}] if cached else system
    return {"model": model, "max_tokens": most, "system": whole, "messages": [{"role": "user", "content": user}]}


def _chat(name, engine, system, user, api_key, model, base, cached=""):
    """Reply con lo que la IA responde. cached: final de la instrucción que se repite de lote en lote (el capítulo
    original): Claude lo guarda en caché si se le marca; OpenAI, DeepSeek y Gemini guardan solos el principio."""
    if engine.get("key") and not api_key:
        raise TranslateError(f"Falta la clave de {name}.")
    if not model:
        raise TranslateError(f"Falta el modelo de {name}.")
    if engine["kind"] == "cli":
        data = cli.ask(name, engine["cli"], model, (system, cached, user))
        report_usage(data)
        return Reply(data["content"])
    if engine["kind"] == "opencode":
        data = opencode.ask(name, model, (system, cached, user), bool(engine.get("configured")))
        report_usage(data)
        return Reply(data["content"], data["finish"])
    base, claude = base.rstrip("/"), engine["kind"] == "anthropic"
    dropped = _DROPPED.setdefault((base, model), set())
    tip = GATEWAY_TIP if engine.get("gateway") else ""
    most = getattr(gate(), "most_output", None)  # tope de respuesta: solo si hay un presupuesto que cuidar
    while True:
        # JSON obligado: menos respuestas con un párrafo de más o de menos, que cuestan partir el lote y repetirlo
        extra = {k: v for k, v in (("temperature", 0.3), ("response_format", {"type": "json_object"}))
                 if k not in dropped and (k, engine["kind"]) != ("response_format", "anthropic")}
        if getattr(gate(), "calm", False):
            extra |= {k: v for k, v in engine.get("calm", {}).items() if k not in dropped}
        if most and not claude:
            extra["max_completion_tokens" if "max_tokens" in dropped else "max_tokens"] = most
        try:
            if claude:
                data = _request(name, lambda: transport._post(f"{base}/messages",
                                                    {"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                                                    claude_body(model, system, cached, user, min(most or 8192, 8192)) | extra),
                                model=model, tip=tip, sent=(system, cached, user), secret=api_key)
                report_usage(data)
                return Reply(_text(data.get("content")), FINISH.get(str(data.get("stop_reason")).lower(), "stop"))
            data = _request(name, lambda: transport._post(f"{base}/chat/completions",
                                                {"Authorization": f"Bearer {api_key}"} if api_key else {},
                                                {"model": model,
                                                 "messages": [{"role": "system",
                                                               "content": system + ("\n\n" + cached if cached else "")},
                                                              {"role": "user", "content": user}]} | extra),
                            model=model, tip=tip, sent=(system, cached, user), secret=api_key)
            report_usage(data)
            choice = data["choices"][0]
            finish = FINISH.get(str(choice.get("finish_reason")).lower(), "stop")
            return Reply(_text(choice["message"].get("content")), "refused" if choice["message"].get("refusal") else finish)
        except TranslateError as e:
            # Modelos que no admiten temperatura (los de razonamiento) o servidores sin modo JSON: sin eso vale igual. Sin
            # tope de respuesta, en cambio, el presupuesto no se puede cumplir: se prueba con su otro nombre y ya está
            bad = next((k for k in extra if e.code == 400 and k in e.detail and k != "max_completion_tokens"), None)
            if not bad:
                raise
            dropped.add(bad)
        except (KeyError, IndexError, TypeError, AttributeError):
            raise TranslateError(f"{name} devolvió una respuesta que no se entiende.") from None
