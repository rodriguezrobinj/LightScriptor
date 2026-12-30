"""Arranque de LightScriptor: python main.py [libro | subcomando CLI]. El código está en lnc/."""
import sys

if __name__ == "__main__":
    if sys.argv[1:2] == ["--complemento"]:
        from lnc.util import pluginhost
        sys.exit(pluginhost.main(sys.argv[2:]))
    from lnc.sesion import cli

    if cli.is_cli_argv(sys.argv[1:]):
        cli.console()
        sys.exit(cli.main(sys.argv[1:]))
    from lnc.ventana import app

    app.main()
