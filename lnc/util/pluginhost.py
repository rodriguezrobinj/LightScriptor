"""El Python de un complemento: ejecuta su .py en un proceso aparte, sin cargar nada más de la aplicación."""
import runpy
import sys
import traceback
from pathlib import Path

HOST = "--complemento"  # con lo que se le pide a main.py: HOST guion peticion.json respuesta.json salida.log


def main(argv):
    script, *rest, log = argv
    sys.stdout = sys.stderr = open(log, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 (el .exe de ventana no tiene salida)
    sys.argv, sys.path[0:0] = [script, *rest], [str(Path(script).parent)]
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1 if e.code else 0
    except BaseException:
        traceback.print_exc()
        return 1
    return 0
