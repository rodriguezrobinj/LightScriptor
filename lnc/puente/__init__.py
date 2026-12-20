"""Puente de Flutter: el motor por stdin/stdout, una línea JSON por mensaje (spec 2026-12-20, «Puente»)."""

import logging
import os

from lnc.util import registro, sidefiles

from .channel import open_std


def main():
    """LightScriptor.exe --puente o python -m lnc.puente. Termina cuando Flutter cierra stdin."""
    registro.setup(sidefiles.SETTINGS.parent)
    log = logging.getLogger("puente")
    channel = open_std()
    if channel is None:
        log.error("Puente: sin stdin o stdout; lo lanza la app Flutter, no se abre a mano")
        return 2
    from .server import Bridge

    log.info("Puente: empieza (proceso %s)", os.getpid())
    Bridge(channel).serve()
    return 0
