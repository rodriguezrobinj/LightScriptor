"""Arranque de LightScriptor: python main.py [libro | subcomando CLI | --puente]. El código está en lnc/."""
import multiprocessing
import sys

if __name__ == "__main__":
    # Antes que nada: en el .exe, el proceso de trabajo vuelve a lanzar el ejecutable y no debe cargar Qt ni el puente
    multiprocessing.freeze_support()
    if sys.argv[1:2] == ["--puente"]:  # el motor de la app Flutter, por stdin y stdout
        from lnc.puente import main as bridge

        sys.exit(bridge())
    from lnc.motor import cli

    if cli.is_cli_argv(sys.argv[1:]):
        cli.console()
        sys.exit(cli.main(sys.argv[1:]))
    from lnc.ventana import app

    app.main()
