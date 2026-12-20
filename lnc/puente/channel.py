"""Tuberías del puente. Se leen y escriben bytes en UTF-8: en el .exe sin consola, stdin y stdout vienen en cp1252."""

import json
import os
import sys
import threading


class Channel:
    def __init__(self, inp, out):
        self.inp, self.out, self.lock = inp, out, threading.Lock()

    def requests(self):
        """Líneas de petición hasta que Flutter cierra la entrada; las vacías no cuentan."""
        for line in self.inp:
            if line.strip():
                yield line

    def send(self, message):
        """Un mensaje, una línea: varios hilos responden a la vez y sus líneas no se mezclan."""
        text = json.dumps(message, ensure_ascii=False)
        try:
            data = text.encode("utf-8") + b"\n"
        except UnicodeEncodeError:
            # Sustitutos sueltos (\ud800) nunca dejan una petición sin respuesta
            data = text.encode("utf-8", errors="replace") + b"\n"
        with self.lock:
            self.out.write(data)
            self.out.flush()


def _point_std(fd, target, std_id):
    """El descriptor fd del proceso pasa a target, también el manejador estándar de Windows (std_id), que es lo que
    copia CreateProcess a cada hijo."""
    os.dup2(target, fd)
    if os.name == "nt":
        import ctypes
        import msvcrt

        ctypes.windll.kernel32.SetStdHandle(std_id, msvcrt.get_osfhandle(fd))


def open_std():
    """Canal sobre stdin y stdout del proceso. El protocolo usa copias de las dos tuberías y los descriptores 0 y 1
    pasan a NUL y a stderr: un print del motor o un aviso de MuPDF escrito desde C rompería el protocolo, y al
    lanzar el proceso de trabajo Windows duplica el stdin del proceso, que se queda esperando mientras otro hilo lo
    lee (abrir no avanzaba hasta la siguiente petición). None sin tuberías (el .exe lanzado a mano)."""
    if sys.stdin is None or sys.stdout is None:
        return None
    sys.stdout.flush()
    inp = os.fdopen(os.dup(sys.stdin.fileno()), "rb")
    out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    nul = os.open(os.devnull, os.O_RDWR)
    _point_std(sys.stdin.fileno(), nul, -10)  # STD_INPUT_HANDLE
    _point_std(1, sys.stderr.fileno() if sys.stderr is not None else nul, -11)  # STD_OUTPUT_HANDLE
    os.close(nul)  # dup2 lo copió: el original sobra
    sys.stdout = sys.stderr if sys.stderr is not None else open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    return Channel(inp, out)
