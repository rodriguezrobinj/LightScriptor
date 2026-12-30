"""Cifrado de las claves API de traducción y gramática: DPAPI en Windows; en otro sistema, su almacén de contraseñas."""

import base64
import ctypes
import secrets
import sys

from lnc.util import credentials, registro

# Claves API cifradas con DPAPI de Windows: solo este usuario en este equipo las puede leer.
# CRYPTPROTECT_UI_FORBIDDEN (0x01) evita que Windows abra diálogos en el proceso de trabajo o en pruebas.
_DPAPI_UI_FORBIDDEN = 0x01
_STORED = "almacen:"  # fuera de Windows, en los ajustes solo va el nombre con que se guardó


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    if sys.platform != "win32":
        raise OSError("DPAPI solo está disponible en Windows.")
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    blob_ptr = ctypes.POINTER(_Blob)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.argtypes = [blob_ptr, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_ulong, blob_ptr]
    fn.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(data, len(data))
    source, out = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), _Blob()
    try:
        if not fn(ctypes.byref(source), None, None, None, None, _DPAPI_UI_FORBIDDEN, ctypes.byref(out)):
            raise OSError("DPAPI")
        try:
            return ctypes.string_at(out.data, out.size)
        finally:
            if out.data and out.size:
                ctypes.memset(out.data, 0, out.size)  # limpia la clave descifrada antes de liberar
            kernel32.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))
    finally:
        if data:
            ctypes.memset(buffer, 0, len(data))


def protect(text):
    """Clave API cifrada, en base64, para guardarla en las preferencias."""
    registro.secret(text)
    if text and sys.platform != "win32":
        name = f"clave-{secrets.token_hex(8)}"
        credentials.put(name, "api", text)
        return _STORED + name
    return base64.b64encode(_dpapi(text.encode("utf-8"), True)).decode("ascii") if text else ""


def kept_key(stored, typed):
    """Lo que se guarda como clave: typed, cifrada. Con el campo vacío se borra solo la de este equipo: en modo
    portable, la de otro PC (que aquí no se lee y el campo muestra vacío) se conserva. Lanza OSError sin DPAPI."""
    if typed:
        return protect(typed)
    return "" if unprotect(stored) else (stored or "")


def unprotect(data):
    """La clave guardada con protect; "" si no se puede leer (otro usuario u otro equipo)."""
    if isinstance(data, str) and data.startswith(_STORED):
        return credentials.get(data.removeprefix(_STORED))
    try:
        return registro.secret(_dpapi(base64.b64decode(data), False).decode("utf-8") if data else "")
    except (OSError, ValueError, AttributeError):
        return ""
