"""Peticiones HTTP a los motores: reintentos, pausa y los fallos en español."""
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .extras import _cancel_event, is_cancelled, register_response, unregister_response

RETRIES = 3


class TranslateError(Exception):
    """Fallo que la ventana muestra tal cual: el mensaje va en español."""
    code, detail = 0, ""  # del error HTTP: _chat mira si la API rechazó un parámetro opcional


class TranslateCancelled(TranslateError):
    """Petición cancelada por el usuario al pausar o cerrar la ventana."""


def _sleep(seconds):
    stop = _cancel_event()
    if stop is None:
        time.sleep(seconds)
    else:
        stop.wait(seconds)


def _read_json(response):
    register_response(response)
    try:
        if is_cancelled():
            raise TranslateCancelled("Traducción pausada.")
        return json.loads(response.read().decode("utf-8"))
    finally:
        unregister_response(response)


def _post(url, headers, body):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"} | headers)
    with urllib.request.urlopen(request, timeout=180) as response:
        return _read_json(response)


def _get(url, headers=None):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"} | (headers or {}))
    with urllib.request.urlopen(request, timeout=60) as response:
        return _read_json(response)


def _form(url, fields):
    """POST de formulario: el texto de Google gratis no cabe siempre en la URL de un GET."""
    request = urllib.request.Request(url, urllib.parse.urlencode(fields).encode(), {"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return _read_json(response)


def _request(name, call, tip="", model=""):
    """Hace la petición con reintentos ante límites de uso y cortes de red; los demás fallos, en español. tip: qué
    hacer si el motor sigue sin responder. model: el pedido, para decir si es él lo que no existe."""
    for attempt in range(RETRIES + 1):
        if is_cancelled():
            raise TranslateCancelled("Traducción pausada.")
        try:
            return call()  # lo ya contestado se guarda aunque se pausara mientras tanto
        except urllib.error.HTTPError as e:
            if is_cancelled():
                raise TranslateCancelled("Traducción pausada.") from e
            if e.code in (401, 403):
                # 401 es solo la clave: el consejo (arrancar la pasarela) confunde; 403 puede ser Google que bloquea
                raise TranslateError(f"{name}: la clave no es válida o no tiene permiso."
                                     f"{tip if e.code == 403 else ''}") from e
            if e.code == 456:
                raise TranslateError("Se acabaron los caracteres de DeepL de este mes.") from e
            if e.code != 429 and e.code < 500:
                detail = e.read().decode("utf-8", "replace")[:300] if e.fp else ""
                if model and e.code in (400, 404) and "model" in detail.lower():
                    error = TranslateError(f"{name}: el modelo «{model}» no existe o no está disponible. Pulsa "
                                           f"«Buscar modelos» y elige otro.")
                else:
                    error = TranslateError(f"{name} respondió con un error {e.code}. {detail}".strip())
                # también en el del modelo: «'temperature' does not support 0.3 with this model» nombra el modelo y
                # _chat debe poder quitar el parámetro y repetir
                error.code, error.detail = e.code, detail
                raise error from e
            reason = f"error {e.code}" + (" (demasiadas peticiones)" if e.code == 429 else "")
            wait = str(e.headers.get("Retry-After") or "") if e.headers else ""
            if wait.isdigit() and attempt < RETRIES:  # el servidor dice cuánto: ni antes (otro 429) ni mucho después
                _sleep(min(int(wait), 60))
                continue
        except (OSError, http.client.HTTPException) as e:
            if is_cancelled():
                raise TranslateCancelled("Traducción pausada.") from e
            reason = str(getattr(e, "reason", e) or type(e).__name__)
        except ValueError as e:  # una página de aviso o de captcha en vez de la respuesta
            if is_cancelled():
                raise TranslateCancelled("Traducción pausada.") from e
            raise TranslateError(f"{name} devolvió una respuesta que no se entiende.{tip}") from e
        if is_cancelled():
            raise TranslateCancelled("Traducción pausada.")
        if attempt < RETRIES:
            _sleep(2 ** attempt * 2)
    raise TranslateError(f"No se pudo traducir con {name}: {reason}. Revisa la conexión y vuelve a "
                         f"intentarlo.{tip}")
