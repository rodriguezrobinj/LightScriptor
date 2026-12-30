"""Contraseñas en el almacén del sistema: el Administrador de credenciales de Windows, el llavero de macOS o Secret Service en Linux. Nunca
en los ajustes ni junto al libro."""
import ctypes
import os
import shutil
import subprocess
import sys

from lnc.util import registro

APP = "LightScriptor"


class NoStore(OSError):
    """Este equipo no tiene dónde guardar una contraseña de forma segura."""


def _windows():
    from ctypes import wintypes

    class Credential(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                    ("LastWritten", wintypes.FILETIME), ("BlobSize", wintypes.DWORD), ("Blob", ctypes.c_void_p), ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(Credential))]
    api.CredWriteW.argtypes = [ctypes.POINTER(Credential), wintypes.DWORD]
    api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    api.CredFree.argtypes = [ctypes.c_void_p]
    return api, Credential


def _tool(*args, text=None):
    """secret-tool (Linux) o security (macOS): (salió bien, lo que dijo)."""
    name = "security" if sys.platform == "darwin" else "secret-tool"
    if not shutil.which(name):
        raise NoStore("No hay un almacén de contraseñas: instala «secret-tool» (libsecret).")
    done = subprocess.run([name, *args], input=text, capture_output=True, text=True, timeout=60)
    return done.returncode == 0, done.stdout.rstrip("\n")


def put(name, user, password):
    """Guarda la contraseña de name. Lanza OSError si no se puede."""
    registro.secret(password)
    if os.name == "nt":
        api, credential = _windows()
        blob = password.encode("utf-16-le")
        buffer = ctypes.create_string_buffer(blob, len(blob) or 1)
        found = credential(Type=1, TargetName=f"{APP}/{name}", UserName=user, BlobSize=len(blob), Blob=ctypes.addressof(buffer),
                           Persist=2)  # genérica, y solo de este equipo
        if not api.CredWriteW(ctypes.byref(found), 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return
    if sys.platform == "darwin":  # shortcut: «security» recibe la clave como argumento, visible un momento en la lista de procesos
        good = _tool("add-generic-password", "-U", "-s", f"{APP}/{name}", "-a", user, "-w", password)[0]
    else:
        good = _tool("store", "--label", f"{APP} {name}", "app", APP, "name", name, text=password)[0]
    if not good:
        raise NoStore("El almacén de contraseñas no la aceptó.")


def get(name):
    """La contraseña de name, o "" si no está."""
    try:
        if os.name == "nt":
            api, credential = _windows()
            found = ctypes.POINTER(credential)()
            if not api.CredReadW(f"{APP}/{name}", 1, 0, ctypes.byref(found)):
                return ""
            try:
                data = ctypes.string_at(found.contents.Blob, found.contents.BlobSize) if found.contents.BlobSize else b""
            finally:
                api.CredFree(found)
            return registro.secret(data.decode("utf-16-le"))
        good, said = _tool(*(("find-generic-password", "-s", f"{APP}/{name}", "-w") if sys.platform == "darwin" else (
            "lookup", "app", APP, "name", name)))
        return registro.secret(said) if good else ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def forget(name):
    """La quita del almacén, si estaba."""
    try:
        if os.name == "nt":
            _windows()[0].CredDeleteW(f"{APP}/{name}", 1, 0)
        elif sys.platform == "darwin":
            _tool("delete-generic-password", "-s", f"{APP}/{name}")
        else:
            _tool("clear", "app", APP, "name", name)
    except (OSError, subprocess.SubprocessError):
        pass
