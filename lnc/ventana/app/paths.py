"""Movido a lnc.sesion.paths: el nombre viejo es el mismo módulo, así un parche en cualquiera de los dos
llega a quien lo lee."""
import sys

from lnc.sesion import paths as _moved

sys.modules[__name__] = _moved
