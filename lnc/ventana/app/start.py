"""Arranque: lo que se apunta al empezar y la comprobación de Chromium del .exe."""

import logging
import platform
import sys
import time
import zipfile
from pathlib import Path

import pymupdf
from PySide6.QtCore import QTimer
from lnc.qt import qtk
from lnc.util import registro, sidefiles, updater
from lnc.util.sidefiles import APP_NAME

from .constants import LOG


def _log_start():
    """Primera línea de cada sesión en el registro: versiones y si hay Chromium, lo que explica muchos fallos. Los
    avisos de Qt y de Chromium, que en el .exe no tenían dónde salir, también van al registro."""
    import PySide6
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    from lnc.editor import webview
    levels = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
              QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
              QtMsgType.QtFatalMsg: logging.CRITICAL}
    qt_log = logging.getLogger("qt")
    qInstallMessageHandler(lambda kind, context, text: qt_log.log(levels.get(kind, logging.INFO), "%s", text))
    freezes, beat = registro.Freezes(), QTimer()  # la ventana que no responde: cuánto y dónde (registro.Freezes)
    beat.timeout.connect(freezes.beat)
    beat.start(100)
    _log_start.keep, _log_start.freezes = beat, freezes  # vivos mientras dure la app
    qtk.log_actions()  # clics, atajos y ventanas: lo que pasó antes de un fallo
    chromium = (("sí, dibuja el procesador" if webview.software() else "sí") if webview.available()
                else f"no ({webview.ERROR or 'apagado'})")
    screen = qtk.app().primaryScreen()
    LOG.info("=== %s v%s · %s · Python %s · Qt %s · PyMuPDF %s · %s · Chromium: %s · pantalla %s a %d %% · %s",
             APP_NAME, updater.APP_VERSION, "exe" if getattr(sys, "frozen", False) else "fuente",
             platform.python_version(),
             PySide6.__version__, pymupdf.VersionBind, platform.platform(), chromium,
             f"{screen.size().width()}×{screen.size().height()}" if screen else "?",
             round(100 * screen.devicePixelRatio()) if screen else 100,
             f"argumentos {sys.argv[1:]}" if sys.argv[1:] else "sin argumentos")
    LOG.debug("Preferencias en %s%s", sidefiles.SETTINGS.parent, " (portable)" if sidefiles.SETTINGS.parent.name == "datos" else "")


def _self_check():
    """¿Arranca de verdad esta versión? La ventana, con una copia de los ajustes de la persona, y un libro pequeño hasta su EPUB. 0 si sí.
    Lo pregunta el instalador antes de dar por buena una actualización (installer/setup.iss). Chromium no cuenta: sin él hay otra vista."""
    import os
    import shutil
    import tempfile
    import threading

    from lnc.motor import convert
    from lnc.sesion import cli

    from . import workers
    from .core import App, Window
    stop = threading.Timer(120, os._exit, (3,))  # colgada tampoco vale
    stop.daemon = True
    stop.start()
    workers.STANDBY = False
    with tempfile.TemporaryDirectory(prefix="lnepub-arranque-", ignore_cleanup_errors=True) as temp:
        mine, sidefiles.SETTINGS = sidefiles.SETTINGS, Path(temp) / "datos" / "ajustes.json"
        sidefiles.SETTINGS.parent.mkdir()
        if mine.is_file():
            shutil.copyfile(mine, sidefiles.SETTINGS)
        window = App(Window())
        source, out = Path(temp) / "libro.md", Path(temp) / "libro.epub"
        source.write_text("# Uno\n\nUna frase con *cursiva*.\n", encoding="utf-8")
        failed = cli.main(["convertir", str(source), "-o", str(out)])
        wrong = "no convirtió el libro" if failed or not out.is_file() else convert.check_epub(out)
        window.close()
    LOG.info("Comprobación de arranque: %s", wrong or "bien")
    return 1 if wrong else 0


def _check_chromium(report):
    """Carga una página de prueba en la vista web y escribe en report «ok N» (sus páginas) o el error. 0 si funcionó.
    Sin esto, un .exe sin alguna DLL de Chromium caía en silencio a la vista de MuPDF."""
    import io

    from lnc.editor import webview
    if not webview.available():
        Path(report).write_text(f"sin Chromium: {webview.ERROR}", encoding="utf-8")
        return 1
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("p.xhtml", '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head>'
                   '<title>p</title></head><body><p>Prueba de Chromium.</p></body></html>')
    began, steps = time.monotonic(), []  # por dónde iba y cuándo: el arranque falla a veces, y «no cargó» no decía nada

    def step(text):
        steps.append(f"{time.monotonic() - began:.1f} s {text}")
    view = webview.EpubView()
    step("vista creada")
    view.loadStarted.connect(lambda: step("empieza a cargar"))
    view.loadFinished.connect(lambda ok: step(f"{'cargada' if ok else 'carga fallida'} {view.url().scheme()}"))
    view.page().renderProcessPidChanged.connect(lambda pid: step(f"proceso {pid}"))
    view.page().renderProcessTerminated.connect(lambda status, code: step(f"proceso terminado: {status.name} ({code})"))
    view.resize(300, 400)
    result = []
    view.paged.connect(result.append)
    view.show_file(data.getvalue(), "p.xhtml", (300, 400))
    qtk.after(30000, lambda: result.append(-1))
    with registro.waiting():  # la espera es a propósito: no es una congelación (salía en el registro con 9 s)
        while not result:
            qtk.app().processEvents()
            time.sleep(0.02)
    step("medida" if result[0] > 0 else "sin respuesta")
    LOG.log(logging.INFO if result[0] > 0 else logging.ERROR, "Arranque de Chromium: %s", " · ".join(steps))
    Path(report).write_text(f"ok {result[0]}" if result[0] > 0 else f"Chromium no cargó la página: {' · '.join(steps)}", encoding="utf-8")
    return 0 if result[0] > 0 else 1
