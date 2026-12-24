"""Escritura atómica y carpeta de ilustraciones, comunes a todos los exportadores."""

import contextlib
import html
import os
from pathlib import Path
from urllib.parse import quote

from lnc.motor.convert.markup import BAD_XML
from lnc.motor.convert.storage import partial_path


def escape(text):
    """Texto listo para XML o HTML (contenido y atributos), sin los caracteres de control que lo romperían."""
    return html.escape(BAD_XML.sub("", str(text or "")), quote=True)


@contextlib.contextmanager
def atomic(out_path):
    """Da la ruta temporal en la que escribir; al acabar bien toma el nombre definitivo y, si algo falla, se borra."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = Path(partial_path(out))
    try:
        yield part
        os.replace(part, out)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


class ImageFolder:
    """Las ilustraciones de «libro.md» en «libro_imagenes/», numeradas; una repetida se escribe una sola vez."""

    def __init__(self, out_path):
        self.path = Path(out_path).with_name(f"{Path(out_path).stem}_imagenes")
        self.names = {}  # datos de la imagen -> nombre de su archivo

    def add(self, data, ext):
        """Escribe la imagen y devuelve su dirección relativa, codificada para un enlace."""
        name = self.names.get(data)
        if name is None:
            name = self.names[data] = f"ilustracion-{len(self.names) + 1:03d}.{ext}"
            with atomic(self.path / name) as part:
                part.write_bytes(data)
        return quote(f"{self.path.name}/{name}")
