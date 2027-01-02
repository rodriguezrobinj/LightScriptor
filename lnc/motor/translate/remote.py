"""Envíos aplazados: el servicio recibe todos los lotes de golpe, los traduce cuando puede y cobra menos. Solo Claude (Message
Batches), según platform.claude.com/docs/en/build-with-claude/batch-processing y /en/api/creating-message-batches, leídas el
27-12-2026: mitad de precio, un día como mucho, resultados 29 días, en cualquier orden y sin cobrar lo que falla, caduca o se
cancela antes de empezar. No hay forma documentada de repetir un envío sin riesgo de pagarlo dos veces: se intenta una vez.
Aquí no se guarda nada (sesion.translation.remote)."""
import json

from . import transport
from .chat import FINISH, Reply, _text, claude_body, found_in, finish_of
from .engines import ENGINES
from .extras import set_gate
from .plan import lot_inputs
from .prompts import translate_messages
from .segments import _fix
from .transport import _request, failure

DISCOUNT = 0.5
KEPT_DAYS = 29
LONGEST = 24  # horas
MOST_LOTS = 10_000  # el servicio admite 100.000 y 256 MB; un libro no llega
FAILED = {"errored": "el servicio no pudo con este lote", "canceled": "se canceló antes de traducirse",
          "expired": "el servicio no llegó a traducirlo en 24 horas"}


def available(order):
    """¿Se puede aplazar este pedido?"""
    return order.kind == "anthropic" and order.mode == "translate" and order.capabilities.batch


def price(order):
    found = order.price
    return found and tuple(value * DISCOUNT for value in found)


class _Once:
    """La puerta de estas peticiones: ningún reintento. lost: salió y no se sabe si llegó."""
    retries, most_output, lost = 0, None, False

    def enter(self, name, model, sent):
        return None

    def leave(self, ticket, data=None, free=False, **_):
        self.lost = data is None and not free


def _call(order, key, call):
    """call(url base, cabeceras), una sola vez. El TranslateError lleva lost: si pudo llegar aunque fallara."""
    door = _Once()
    set_gate(door)
    base = (order.base or ENGINES[order.engine]["base"]).rstrip("/")
    try:
        return _request(order.engine, lambda: call(f"{base}/messages/batches", {"x-api-key": key, "anthropic-version": "2023-06-01"}),
                        secret=key)
    except transport.TranslateError as error:
        error.lost = door.lost
        raise
    finally:
        set_gate(None)


def output_of(order, lot):
    """Tokens de respuesta que se piden como mucho para un lote: con esto se sabe lo máximo que puede costar."""
    return min(order.capabilities.output, 8192, max(1024, lot.output * 2 + 512))


def request_of(order, lot, name, summary=""):
    """La petición de un lote. Cada una se entiende sola: van a la vez, y ninguna puede esperar a la traducción de otra. Los
    párrafos de antes que ya estén traducidos van con su traducción; los demás, solo en original."""
    glossary, before, style = lot_inputs(order, lot, summary)
    system, shared, user = translate_messages([u.text for u in lot.units], order.src, order.dst, glossary, before, style)
    model = order.model or ENGINES[order.engine].get("model", "")
    return {"custom_id": name, "params": claude_body(model, "\n\n".join(filter(None, (system, shared))), "", user,
                                                      output_of(order, lot))}


def send(order, key, requests):
    """Entrega los lotes. Devuelve el id con el que el servicio los conoce."""
    data = _call(order, key, lambda url, headers: transport._post(url, headers, {"requests": requests}))
    found = data.get("id") if isinstance(data, dict) else None
    if not isinstance(found, str) or not found:
        error = failure(f"{order.engine} recibió el envío y su respuesta no se entiende.", "red")
        error.lost = True
        raise error
    return found


def check(order, key, batch):
    """{"ended", "counts": {estado: lotes}, "expires"} de un envío."""
    data = _call(order, key, lambda url, headers: transport._get(f"{url}/{batch}", headers))
    counts = data.get("request_counts") if isinstance(data, dict) else None
    if not isinstance(counts, dict) or not isinstance(data.get("processing_status"), str):
        raise failure(f"{order.engine} devolvió un estado que no se entiende.", "red")
    return {"ended": data["processing_status"] == "ended", "expires": str(data.get("expires_at") or ""),
            "counts": {str(k): v for k, v in counts.items() if isinstance(v, int)}}


def cancel(order, key, batch):
    """Pide que no traduzca más. Lo que ya estuviera hecho se cobra y se puede recoger cuando acabe de cancelarse."""
    _call(order, key, lambda url, headers: transport._post(f"{url}/{batch}/cancel", headers, {}))


def results(order, key, batch):
    """[(nombre del lote, clase, mensaje o None)] tal como llegan: en cualquier orden, quizá con repetidos o líneas rotas. La
    dirección se construye aquí: la que dice la respuesta podría llevar la clave a otro servidor."""
    out = []
    for line in _call(order, key, lambda url, headers: transport._lines(f"{url}/{batch}/results", headers)):
        try:
            data = json.loads(line)
            result = data["result"]
            kind = str(result["type"])
            if kind == "errored" and transport.refusal(result):
                kind = "politica"
            out.append((str(data["custom_id"]), kind, result.get("message")))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # ese lote queda sin resultado, y así se dice
    return out


def read(texts, message, name):
    """([traducción o None], {posición: por qué falta}) de la respuesta a un lote."""
    if not isinstance(message, dict):
        return [None] * len(texts), dict.fromkeys(range(len(texts)), f"{name} devolvió una respuesta que no se entiende.")
    reply = Reply(_text(message.get("content")), FINISH.get(str(message.get("stop_reason")).lower(), "stop"))
    found = found_in(reply, len(texts))
    why = (str(transport.policy_error(name)) if transport.refusal(message) or finish_of(reply) == "refused"
           else f"{name} no devolvió la traducción de un párrafo.")
    out = [_fix(text, found[n]) if n in found else None for n, text in enumerate(texts)]
    return out, {n: why for n, text in enumerate(out) if not text}
