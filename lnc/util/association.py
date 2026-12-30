"""Que Windows abra los .lncproj con LightScriptor al hacer doble clic: solo para este usuario, si lo pide, y se puede deshacer:
la aplicación que hubiera antes vuelve a su sitio."""
import os
import sys
from pathlib import Path

PROG_ID = "LightScriptor.Project"
EXT = ".lncproj"
BASE = r"Software\Classes"


def command():
    """La orden que abre un proyecto: el .exe o, sin él, este Python con main.py."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" "%1"'
    return f'"{sys.executable}" "{Path(__file__).parents[2] / "main.py"}" "%1"'


def available():
    return os.name == "nt"


def _get(key, name=""):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return ""


def _set(key, value, name=""):
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, access=winreg.KEY_WRITE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)


def _drop(key):
    """Borra una clave con todo lo de dentro."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, access=winreg.KEY_READ) as k:
            names = [winreg.EnumKey(k, n) for n in range(winreg.QueryInfoKey(k)[0])]
    except OSError:
        return
    for name in names:
        _drop(rf"{key}\{name}")
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)


def _tell():
    """Avisa al Explorador de que cambió un tipo de archivo."""
    import ctypes
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


def registered(base=BASE):
    return available() and _get(rf"{base}\{EXT}") == PROG_ID and _get(rf"{base}\{PROG_ID}\shell\open\command") == command()


def register(base=BASE):
    before = _get(rf"{base}\{EXT}")
    if before and before != PROG_ID:
        _set(rf"{base}\{PROG_ID}", before, "Antes")
    _set(rf"{base}\{PROG_ID}", "Proyecto de LightScriptor")
    if getattr(sys, "frozen", False):
        _set(rf"{base}\{PROG_ID}\DefaultIcon", f'"{sys.executable}",0')
    _set(rf"{base}\{PROG_ID}\shell\open\command", command())
    _set(rf"{base}\{EXT}", PROG_ID)
    _tell()


def unregister(base=BASE):
    before = _get(rf"{base}\{PROG_ID}", "Antes")
    if _get(rf"{base}\{EXT}") == PROG_ID:
        if before:
            _set(rf"{base}\{EXT}", before)
        else:
            _drop(rf"{base}\{EXT}")
    _drop(rf"{base}\{PROG_ID}")
    _tell()
