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


def open_std():
    """Canal sobre stdin y stdout del proceso. El descriptor 1 pasa a stderr: un print del motor o un aviso de
    MuPDF escrito desde C rompería el protocolo. None sin tuberías (el .exe lanzado a mano)."""
    if sys.stdin is None or sys.stdout is None:
        return None
    sys.stdout.flush()
    out = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    err = sys.stderr.fileno() if sys.stderr is not None else os.open(os.devnull, os.O_WRONLY)
    os.dup2(err, 1)
    sys.stdout = sys.stderr if sys.stderr is not None else open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    return Channel(sys.stdin.buffer, out)
