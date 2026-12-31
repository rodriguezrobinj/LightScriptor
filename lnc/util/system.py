"""Lo que cada sistema hace a su manera: dónde van los datos, cerrar un proceso con los suyos, candados, abrir un archivo o su carpeta
y las unidades de quitar y poner. Windows es la referencia; en Linux y macOS, lo equivalente. Las claves, en credentials.py; las voces,
en lnc.motor.audio.voices; la barra de título, en lnc.qt."""
import contextlib
import ctypes
import errno
import getpass
import multiprocessing
import os
import signal
import subprocess
import sys
from pathlib import Path

WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # sin consola negra
HOME = Path(os.environ.get("SystemRoot") or "C:/Windows")
EXPLORER = str(HOME / "explorer.exe")  # por su ruta: uno puesto en la carpeta del libro no se ejecuta en su lugar
if not WINDOWS:  # como en Windows, un intérprete limpio: el servidor de procesos de Linux guarda el entorno de cuando arrancó
    multiprocessing.set_start_method("spawn", force=True)


def data_home():
    """La carpeta donde las aplicaciones guardan sus datos."""
    if given := os.environ.get("APPDATA"):  # en Windows, siempre; en las pruebas, la suya
        return Path(given)
    if WINDOWS:
        return Path.home()
    return Path.home() / "Library" / "Application Support" if MAC else Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def kill_tree(pid, seconds=10):
    """Mata un proceso con los que lanzó: terminate() solo mataba a ese y los suyos seguían gastando CPU o GPU."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        if WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=seconds, creationflags=NO_WINDOW)
            return
        said = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=seconds).stdout
        children = {}
        for line in said.splitlines():
            child, parent = map(int, line.split())
            children.setdefault(parent, []).append(child)
        doomed = [pid]
        for one in doomed:  # crece mientras se recorre: hijos, nietos…
            doomed += children.get(one, [])
        for one in doomed:
            with contextlib.suppress(OSError):
                os.kill(one, signal.SIGKILL)


def lock(file, wait=False):
    """Candado del sistema sobre un archivo abierto: si el proceso muere, se suelta solo. Lanza OSError si lo tiene otro."""
    if WINDOWS:
        import msvcrt
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))


def open_file(path):
    """Lo abre el programa que tenga puesto el sistema. Lanza OSError si no hay."""
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(["open" if MAC else "xdg-open", str(path)])


def show_in_folder(path, select=True):
    """Abre la carpeta de path con él elegido, donde se puede. Lanza OSError si no hay con qué."""
    path = Path(path)
    if WINDOWS:
        subprocess.Popen([EXPLORER, f"/select,{path}" if select and path.is_file() else str(path if path.is_dir() else path.parent)])
    elif MAC and select and path.is_file():
        subprocess.Popen(["open", "-R", str(path)])
    else:
        open_file(path if path.is_dir() else path.parent)


def drives():
    """Unidades extraíbles con disco: [(raíz, etiqueta)]. Los lectores MTP no tienen letra y no salen; un lector de tarjetas vacío falla en
    GetVolumeInformationW y se salta."""
    if not WINDOWS:
        roots = [Path("/Volumes")] if MAC else [Path(base) / getpass.getuser() for base in ("/run/media", "/media")]
        return [(str(p), p.name) for root in roots if root.is_dir() for p in sorted(root.iterdir()) if p.is_mount()]
    k32 = ctypes.windll.kernel32
    mask, found = k32.GetLogicalDrives(), []
    for n in range(26):
        root = f"{chr(65 + n)}:\\"
        if mask >> n & 1 and k32.GetDriveTypeW(root) == 2:  # DRIVE_REMOVABLE
            label = ctypes.create_unicode_buffer(261)
            if k32.GetVolumeInformationW(root, label, 261, None, None, None, None, 0):
                found.append((root, label.value or "USB"))
    return found


def disk_reason(e):
    """Por qué falló un archivo y qué hacer, para acabar una frase: Python lo dice en inglés («Permission denied»). Lo que no es del
    disco trae ya su texto."""
    said = getattr(e, "strerror", None)
    if said and e.errno is not None and getattr(e, "winerror", None) is None and said != os.strerror(e.errno):
        return said  # no es la frase de fábrica: quien lo lanzó ya contó qué pasó
    if isinstance(e, PermissionError):
        return "está abierto en otro programa o la carpeta es de solo lectura. Cierra ese programa o elige otra carpeta"
    if isinstance(e, FileNotFoundError):
        return "no está donde estaba: puede que se haya movido, borrado o que falte conectar el disco"
    if getattr(e, "errno", None) == errno.ENOSPC:
        return "no queda espacio en el disco. Libera espacio o elige otro"
    return str(getattr(e, "strerror", "") or e)
