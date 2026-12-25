"""Una petición a una IA (OpenAI y compatibles, Claude) y la lectura de su respuesta en JSON."""
import json

from . import transport
from .engines import GATEWAY_TIP
from .extras import report_usage
from .transport import TranslateError, _request


class _Mismatch(Exception):
    """La IA no devolvió un párrafo por cada uno de la entrada."""


def _json(reply):
    """El objeto JSON de la respuesta de la IA, que a veces lo envuelve en ```json … ``` o lo comenta."""
    try:
        data = json.loads(reply[reply.find("{"):reply.rfind("}") + 1])
    except ValueError:
        raise _Mismatch() from None
    if not isinstance(data, dict):
        raise _Mismatch()
    return data


def _parse(reply, count):
    """Las traducciones de la respuesta de la IA, en orden; _Mismatch si falta o sobra alguna."""
    data = _json(reply)
    out = [data.get(str(n + 1)) for n in range(count)]
    if not all(isinstance(t, str) and t.strip() for t in out) or len(data) != count:
        raise _Mismatch()
    return out


_DROPPED = {}  # (URL, modelo) -> parámetros opcionales que esa API rechazó: no se le vuelven a mandar


def _chat(name, engine, system, user, api_key, model, base, cached=""):
    """Texto con que la IA responde. cached: final de la instrucción que se repite de lote en lote (el capítulo
    original): Claude lo guarda en caché si se le marca; OpenAI, DeepSeek y Gemini guardan solos el principio."""
    if engine.get("key") and not api_key:
        raise TranslateError(f"Falta la clave de {name}.")
    if not model:
        raise TranslateError(f"Falta el modelo de {name}.")
    base = base.rstrip("/")
    dropped = _DROPPED.setdefault((base, model), set())
    tip = GATEWAY_TIP if engine.get("gateway") else ""
    while True:
        # JSON obligado: menos respuestas con un párrafo de más o de menos, que cuestan partir el lote y repetirlo
        extra = {k: v for k, v in (("temperature", 0.3), ("response_format", {"type": "json_object"}))
                 if k not in dropped and (k, engine["kind"]) != ("response_format", "anthropic")}
        try:
            if engine["kind"] == "anthropic":
                whole = [{"type": "text", "text": system},
                         {"type": "text", "text": cached, "cache_control": {"type": "ephemeral"}}] if cached else system
                data = _request(name, lambda: transport._post(f"{base}/messages",
                                                    {"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                                                    {"model": model, "max_tokens": 8192, "system": whole,
                                                     "messages": [{"role": "user", "content": user}]} | extra),
                                model=model, tip=tip)
                report_usage(data)
                return "".join(part.get("text", "") for part in data.get("content", ()))
            data = _request(name, lambda: transport._post(f"{base}/chat/completions",
                                                {"Authorization": f"Bearer {api_key}"} if api_key else {},
                                                {"model": model,
                                                 "messages": [{"role": "system",
                                                               "content": system + ("\n\n" + cached if cached else "")},
                                                              {"role": "user", "content": user}]} | extra),
                            model=model, tip=tip)
            report_usage(data)
            return data["choices"][0]["message"]["content"] or ""
        except TranslateError as e:
            # Modelos que no admiten temperatura (los de razonamiento) o servidores sin modo JSON: sin eso vale igual
            bad = next((k for k in extra if e.code == 400 and k in e.detail), None)
            if not bad:
                raise
            dropped.add(bad)
        except (KeyError, IndexError, TypeError, AttributeError):
            raise TranslateError(f"{name} devolvió una respuesta que no se entiende.") from None
