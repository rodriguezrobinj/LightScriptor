"""Movido a lnc.sesion.conversion: el nombre viejo es el mismo módulo, así un parche en cualquiera de los dos
llega a quien lo lee."""
import sys

from lnc.sesion import conversion as _moved

sys.modules[__name__] = _moved
