"""Peticiones HTTP a los motores: reintentos, pausa y los fallos en español."""
import datetime
import email.utils
import http.client
import json
import math
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .extras import _cancel_event, cut, gate, is_cancelled, register_response, unregister_response

RETRIES = 3
LONGEST_WAIT = 900  # segundos: si el servidor pide más, se para y se dice cuándo volver
TOTAL = 600  # segundos que puede tardar una respuesta entera: el tope de urlopen es entre dato y dato


class TranslateError(Exception):
    """Fallo que la ventana muestra tal cual: el mensaje va en español."""
    code, detail = 0, ""  # del error HTTP: _chat mira si la API rechazó un parámetro opcional
    kind = ""  # "clave", "saldo", "cuota", "red", "modelo", "tamaño", "contenido", "presupuesto", "politica"
    retry_at = 0.0  # con "cuota": cuándo se puede volver a pedir
    got = None  # lo que el lote ya tenía traducido al fallar (tasks.attempt): está pagado
    lost = False  # salió y no se sabe si llegó: quizá se cobró (remote)
    said = False  # quien guarda ya sabe qué párrafos se quedaron sin traducir

    @property
    def everywhere(self):
        """¿Le pasaría lo mismo a cualquier otro capítulo?"""
        return self.kind in ("clave", "saldo", "cuota", "red", "modelo", "presupuesto", "disco", "politica")


def failure(message, kind="", code=0, detail=""):
    error = TranslateError(message)
    error.kind, error.code, error.detail = kind, code, detail
    return error


class TranslateCancelled(TranslateError):
    """Petición cancelada por el usuario al pausar o cerrar la ventana."""


def _sleep(seconds):
    stop = _cancel_event()
    if stop is None:
        time.sleep(seconds)
    else:
        stop.wait(seconds)


def _read(response):
    register_response(response)
    late = threading.Timer(TOTAL, cut, (response,))
    late.daemon = True
    late.start()
    try:
        if is_cancelled():
            raise TranslateCancelled("Traducción pausada.")
        return response.read().decode("utf-8")
    finally:
        late.cancel()
        unregister_response(response)


def _read_json(response):
    return json.loads(_read(response))


def _post(url, headers, body):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    for name, value in headers.items():  # la clave no sigue una redirección: acabaría en otro servidor
        request.add_unredirected_header(name, value)
    with urllib.request.urlopen(request, timeout=180) as response:
        return _read_json(response)


def _get(url, headers=None):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for name, value in (headers or {}).items():
        request.add_unredirected_header(name, value)
    with urllib.request.urlopen(request, timeout=60) as response:
        return _read_json(response)


def _lines(url, headers):
    """Las líneas de una respuesta que trae un JSON en cada una."""
    request = urllib.request.Request(url)
    for name, value in headers.items():
        request.add_unredirected_header(name, value)
    with urllib.request.urlopen(request, timeout=180) as response:
        return _read(response).split("\n")  # splitlines también corta en U+2028, que puede ir dentro de un texto


def _form(url, fields):
    """POST de formulario: el texto de Google gratis no cabe siempre en la URL de un GET."""
    request = urllib.request.Request(url, urllib.parse.urlencode(fields).encode(), {"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return _read_json(response)


def retry_after(value):
    """Segundos que pide esperar «Retry-After»: un número o una fecha. None si no lo dice o no se entiende."""
    value = str(value or "").strip()
    if re.fullmatch(r"\d+(\.\d+)?", value):
        return math.ceil(float(value))
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return max(0, math.ceil(when.timestamp() - time.time()))


def _never_left(error):
    """¿El fallo es de antes de enviar nada? Entonces seguro que no se cobra."""
    reason = getattr(error, "reason", error)
    return isinstance(reason, (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError))


CREDIT = re.compile(r"insufficient[_ ](?:quota|balance|credit|funds)|exceeded your current quota|credit balance|billing", re.I)
TOO_LONG = re.compile(r"context[_ ]length|maximum context|too (?:long|many tokens|large)|reduce the length|prompt is too", re.I)


POLICY_CODES = {"content_filter", "content_filtered", "refusal", "refused", "safety", "recitation",
                "prohibited_content", "blocked_reason", "blocklist", "image_safety", "spii", "content_policy_violation"}
POLICY_DETAIL = re.compile(r"\b(?:content[_ -]filter(?:ed)?|content[_ -]policy[_ -]violation|responsibleaipolicyviolation|"
                           r"prohibited_content|safety[_ -]filter|blocked by (?:the )?(?:safety|content) policy)\b", re.I)
REFUSAL = re.compile(r"\b(?:can(?:no|['’])t|unable to|won['’]t) (?:\w+ )?(?:help|assist|comply|continue|translate|provide|"
                     r"process|fulfill)|\bno puedo (?:ayudar|traducir|continuar|procesar)", re.I)


def policy_error(name):
    return failure(f"{name} se negó a procesar la petición por sus políticas de contenido. Se detuvieron los nuevos envíos. "
                   "Se conserva lo ya traducido. No vuelvas a enviar el contenido rechazado. Revisa las políticas del proveedor.",
                   "politica")


def response_message(data):
    choices = data.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") or data
    return choice, message if isinstance(message, dict) else {}


def refusal(data):
    """Detecta la negativa antes de ceder el turno a otro lote. No examina el diálogo dentro del JSON traducido."""
    if not isinstance(data, dict):
        return False
    choice, message = response_message(data)
    reason = choice.get("finish_reason") or data.get("stop_reason") or data.get("finish")
    feedback = data.get("promptFeedback")
    if str(reason).lower() in POLICY_CODES or isinstance(feedback, dict) and feedback.get("blockReason"):
        return True
    if data.get("error") and POLICY_DETAIL.search(str(data["error"])):
        return True
    content = message.get("content")
    if isinstance(content, list):
        if any(p.get("type") == "refusal" for p in content if isinstance(p, dict)):
            return True
        content = "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return bool(message.get("refusal") or isinstance(content, str) and "{" not in content and REFUSAL.search(content))


def _refusal_of(name, error, model, tip, secret=""):
    """El TranslateError de una respuesta HTTP que repetir no arregla, o None si hay que esperar y repetir. secret: la clave,
    por si el servidor la repite en su mensaje, que se enseña y se guarda."""
    code = error.code
    try:
        detail = error.read(20_000).decode("utf-8", "replace") if error.fp else ""
    except (OSError, ValueError, http.client.HTTPException):
        detail = ""
    if POLICY_DETAIL.search(detail):
        return policy_error(name)
    detail = (detail.replace(secret, "…") if secret else detail)[:300]  # tapada antes de cortar: a medias no se reconocería
    if code in (401, 403):
        # 401 es solo la clave: el consejo (arrancar la pasarela) confunde; 403 puede ser Google que bloquea
        return failure(f"{name}: la clave no es válida o no tiene permiso.{tip if code == 403 else ''}", "clave", code)
    if code == 456:
        return failure("Se acabaron los caracteres de DeepL de este mes.", "saldo", code)
    if code == 402 or (code == 429 and CREDIT.search(detail)):
        return failure(f"{name}: se acabó el saldo de la cuenta. Recárgalo o elige otro motor; lo traducido está guardado.",
                       "saldo", code, detail)
    if code == 429 and name == "OpenRouter" and getattr(gate(), "probing", False):
        # El límite del proveedor que sirve un modelo no agota por sí solo la cuenta de OpenRouter.
        error_info = failure("OpenRouter ha limitado las peticiones (429).", "cuota", code)
        low = detail.lower()
        if any(s in low for s in ("free-models-per-day", "free-models-per-min", "per day", "per minute",
                                  "daily limit", "account", "api key", "per user", "per ip")):
            error_info.scope = "account"
        elif "upstream" in low or "model is rate" in low or "per-model" in low:
            error_info.scope = "model"
        else:
            error_info.scope = "unknown"
        wait = retry_after(error.headers.get("Retry-After")) if error.headers else None
        if wait:
            error_info.retry_at = time.time() + wait
        return error_info
    if code == 429 or code >= 500:
        return None
    if model and code in (400, 404) and "model" in detail.lower() and not TOO_LONG.search(detail):
        # detail también aquí: «'temperature' does not support 0.3 with this model» nombra el modelo y _chat debe poder
        # quitar el parámetro y repetir
        return failure(f"{name}: el modelo «{model}» no existe o no está disponible. Pulsa «Buscar modelos» y elige otro.",
                       "modelo", code, detail)
    kind = "tamaño" if code == 413 or TOO_LONG.search(detail) else ""
    return failure(f"{name} respondió con un error {code}. {detail}".strip(), kind, code, detail)


def _request(name, call, tip="", model="", sent=(), secret=""):
    """Hace la petición con reintentos ante límites de uso y cortes de red; los demás fallos, en español. tip: qué
    hacer si el motor sigue sin responder. model: el pedido, para decir si es él lo que no existe. sent: los textos que
    salen, para la puerta del hilo (extras.set_gate), que cada envío tiene que pasar: puede hacerlo esperar o negarse. secret:
    la clave, para que no salga en ningún mensaje."""
    door = gate()
    reason, kind, last = "", "red", door.retries if door else RETRIES
    for attempt in range(last + 1):
        if is_cancelled():
            raise TranslateCancelled("Traducción pausada.")
        ticket = door.enter(name, model, sent) if door else None
        wait = None
        try:
            data = call()  # lo ya contestado se guarda aunque se pausara mientras tanto
            blocked = bool(sent) and refusal(data)
            if door:
                door.leave(ticket, data, fatal=blocked)
            if blocked:
                error = policy_error(name)
                error.content = response_message(data)[1].get("content")
                raise error
            return data
        except urllib.error.HTTPError as e:
            wait = retry_after(e.headers.get("Retry-After")) if e.headers and e.code in (429, 503) else None
            fatal = _refusal_of(name, e, model, tip, secret)
            if door:  # un 5xx puede haberse cobrado y su reserva se queda; saturado (503, 529) no llegó a hacerlo
                full = e.code in (429, 503, 529)
                door.leave(ticket, free=e.code < 500 or full, busy=full, wait=wait, error=f"HTTP {e.code}",
                           fatal=bool(fatal and fatal.everywhere))
            if is_cancelled():
                raise TranslateCancelled("Traducción pausada.") from e
            if fatal:
                raise fatal from e
            reason = f"error {e.code}" + (" (demasiadas peticiones)" if e.code == 429 else "")
            kind = "cuota" if e.code == 429 else "red"
        except (OSError, http.client.HTTPException) as e:
            if door:
                door.leave(ticket, free=_never_left(e), error=type(getattr(e, "reason", e)).__name__)
                if getattr(door, "price", None) != (0.0, 0.0) and not _never_left(e):
                    last = min(last, attempt + 1)  # quizá se cobró: se repite una vez, no tres
            if is_cancelled():
                raise TranslateCancelled("Traducción pausada.") from e
            reason = str(getattr(e, "reason", e) or type(e).__name__)
            if isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError):
                break  # el certificado no va a cambiar por insistir
        except ValueError as e:  # una página de aviso o de captcha en vez de la respuesta
            if door:
                door.leave(ticket, error="respuesta que no es JSON")
            if is_cancelled():
                raise TranslateCancelled("Traducción pausada.") from e
            raise failure(f"{name} devolvió una respuesta que no se entiende.{tip}", "red") from e
        if is_cancelled():
            raise TranslateCancelled("Traducción pausada.")
        if wait is not None and wait > LONGEST_WAIT:
            error = failure(f"{name} pide esperar {round(wait / 60)} minutos antes de seguir. Lo traducido está guardado: "
                            f"continúa más tarde o elige otro motor.", "cuota")
            error.retry_at = time.time() + wait
            raise error
        if attempt >= last:
            break
        if not door:  # con puerta, la espera es de todos y la pone ella
            _sleep(wait if wait is not None else 2 ** attempt * 2)  # lo que dice el servidor: antes daría otro 429
    raise failure(f"No se pudo traducir con {name}: {reason}. Revisa la conexión y vuelve a intentarlo.{tip}", kind)
