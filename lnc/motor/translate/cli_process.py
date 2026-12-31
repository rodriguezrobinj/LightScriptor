"""Procesos de traducción sin consola. El texto viaja por entrada estándar."""
import subprocess
import time

from .extras import is_cancelled
from .transport import TranslateCancelled, failure


def _check():
    if is_cancelled():
        raise TranslateCancelled("Traducción pausada.")


def run(name, exe, args, root, env, prompt, timeout):
    _check()
    with subprocess.Popen([exe, *args], cwd=root, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        message = prompt.encode("utf-8")
        end = time.monotonic() + timeout
        try:
            while True:
                _check()
                if time.monotonic() >= end:
                    raise failure(f"{name} tardó demasiado en responder. Comprueba la conexión.", "red")
                try:
                    output, _ = process.communicate(message, timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    message = None
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        _check()
        return process.returncode, output.decode("utf-8", errors="replace")
