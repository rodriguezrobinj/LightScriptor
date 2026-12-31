"""Firma Authenticode de un archivo, comprobada por Windows (WinVerifyTrust): si está entera, si su certificado vale y quién firma.
Sin interfaz gráfica ni programas externos."""
import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

VALID, UNSIGNED, INVALID, UNAVAILABLE = "válida", "sin firma", "no válida", "sin comprobar"
NO_SIGNATURE = {0x800B0100, 0x800B0003, 0x800B0001}  # sin firma, tipo de archivo o proveedor desconocido
# Windows no pudo preguntar si el certificado está revocado: no es una firma mala, pero tampoco una comprobada
OFFLINE = {0x80092013, 0x80092012, 0x800B010E}


@dataclass(frozen=True)
class Signature:
    state: str
    publisher: str = ""  # el nombre común (CN) del certificado: sigue igual al renovarlo; la huella no
    code: int = 0


class _File(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("path", wintypes.LPCWSTR), ("handle", wintypes.HANDLE), ("subject", ctypes.c_void_p)]


class _Data(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("policy", ctypes.c_void_p), ("sip", ctypes.c_void_p), ("ui", wintypes.DWORD),
                ("revocation", wintypes.DWORD), ("choice", wintypes.DWORD), ("file", ctypes.POINTER(_File)), ("action", wintypes.DWORD),
                ("state", wintypes.HANDLE), ("url", wintypes.LPCWSTR), ("flags", wintypes.DWORD), ("context", wintypes.DWORD),
                ("settings", ctypes.c_void_p)]


class _Cert(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("cert", ctypes.c_void_p)]


def _publisher(trust, state):
    """El CN del que firma, o «»."""
    for name in ("WTHelperProvDataFromStateData", "WTHelperGetProvSignerFromChain", "WTHelperGetProvCertFromChain"):
        getattr(trust, name).restype = ctypes.c_void_p
    data = trust.WTHelperProvDataFromStateData(ctypes.c_void_p(state))
    signer = data and trust.WTHelperGetProvSignerFromChain(ctypes.c_void_p(data), 0, False, 0)
    found = signer and trust.WTHelperGetProvCertFromChain(ctypes.c_void_p(signer), 0)
    if not found:
        return ""
    cert, text = ctypes.cast(found, ctypes.POINTER(_Cert)).contents.cert, ctypes.create_unicode_buffer(512)
    ctypes.WinDLL("crypt32").CertGetNameStringW(ctypes.c_void_p(cert), 3, 0, ctypes.c_char_p(b"2.5.4.3"), text, len(text))
    return text.value


def verify(path):
    """La Signature de path. Nunca falla: lo que no se pudo comprobar es UNAVAILABLE."""
    if sys.platform != "win32":
        return Signature(UNAVAILABLE)
    try:
        trust = ctypes.WinDLL("wintrust")
        # WINTRUST_ACTION_GENERIC_VERIFY_V2: {00AAC56B-CD44-11D0-8CC2-00C04FC295EE}
        action = (ctypes.c_ubyte * 16)(0x6B, 0xC5, 0xAA, 0x00, 0x44, 0xCD, 0xD0, 0x11, 0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE)
        file = _File(ctypes.sizeof(_File), str(path), None, None)
        # sin ventanas (2), con revocación de toda la cadena (1), un archivo (1), dejando abierto el resultado (1)
        data = _Data(ctypes.sizeof(_Data), None, None, 2, 1, 1, ctypes.pointer(file), 1, None, None, 0x80, 0, None)
        trust.WinVerifyTrust.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p]
        trust.WinVerifyTrust.restype = ctypes.c_long
        code = trust.WinVerifyTrust(None, action, ctypes.byref(data)) & 0xFFFFFFFF
        try:
            who = _publisher(trust, data.state) if data.state else ""
        finally:
            data.action = 2  # cerrar
            trust.WinVerifyTrust(None, action, ctypes.byref(data))
    except (OSError, AttributeError, ValueError):
        return Signature(UNAVAILABLE)
    state = VALID if not code else UNSIGNED if code in NO_SIGNATURE else UNAVAILABLE if code in OFFLINE else INVALID
    return Signature(state, who, code)
