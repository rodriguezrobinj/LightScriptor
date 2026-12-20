"""Movido a lnc.sesion.migrate: el nombre viejo es el mismo módulo, así un parche en cualquiera de los dos
llega a quien lo lee."""
import sys

from lnc.sesion import migrate as _moved

sys.modules[__name__] = _moved
