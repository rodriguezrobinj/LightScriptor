"""Exportación e importación segura de paquetes de tema (.lnstyle en JSON o ZIP)."""

import io
import json
import os
from pathlib import Path
from typing import NamedTuple
import zipfile
import zlib

from .tokens import DesignTheme, ThemeError, missing_fonts, safe_icon, theme_from_dict, theme_to_dict

MAX_PACKAGE_BYTES = 4 * 1024 * 1024  # 4 MB máximo para evitar bombas ZIP o archivos desmesurados
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_ALLOWED_ENTRIES = frozenset({"tema.json", "separador.svg", "muestra.png"})


class ImportedTheme(NamedTuple):
    """Resultado de importar un archivo .lnstyle: tema validado, fuentes ausentes en este equipo y muestra PNG."""
    theme: DesignTheme
    missing_fonts: list
    preview: bytes


def _reject_constant(token):
    raise ThemeError(f"Valor JSON no permitido: {token}.")


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ThemeError(f"Clave JSON repetida: «{key}».")
        obj[key] = value
    return obj


def _loads_strict(raw_bytes):
    """Decodifica JSON UTF-8 sin NaN/Infinity ni claves repetidas; cualquier fallo sale como ThemeError."""
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ThemeError("El archivo de tema no está codificado en UTF-8 válido.") from exc
    try:
        data = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys)
    except ThemeError:
        raise
    except (json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise ThemeError(f"El archivo JSON del tema está dañado o mal formado: {exc}.") from exc
    if not isinstance(data, dict):
        raise ThemeError("El archivo de tema debe contener un objeto JSON en la raíz.")
    return data


def export_theme(theme, path, preview=b""):
    """Guarda un tema en path (.lnstyle) de forma atómica: JSON legible si no hay icono ni muestra, o ZIP con
    tema.json, separador.svg y muestra.png. Nunca se empaquetan archivos de fuentes ni rutas del equipo."""
    # Nunca se empaquetan fuentes (.ttf/.otf) ni rutas locales (*_file): evita redistribuir licencias y atar el tema al equipo.
    path = Path(path)
    if preview:
        if not isinstance(preview, (bytes, bytearray)) or not bytes(preview).startswith(_PNG_MAGIC):
            raise ThemeError("La muestra del tema debe ser una imagen PNG válida.")
        if len(preview) > MAX_PACKAGE_BYTES:
            raise ThemeError("La muestra del tema supera el tamaño máximo de 4 MB.")
    data = theme_to_dict(theme)
    icon = theme.blocks.separator_icon
    if icon:
        safe_icon(icon)

    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not icon and not preview:
            payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
            tmp.write_text(payload, encoding="utf-8")
        else:
            if icon:
                # El icono va como separador.svg dentro del paquete ZIP para no duplicarlo en tema.json.
                data["blocks"]["separator_icon"] = ""
            json_bytes = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("tema.json", json_bytes)
                if icon:
                    z.writestr("separador.svg", icon.encode("utf-8"))
                if preview:
                    z.writestr("muestra.png", bytes(preview))
        os.replace(tmp, path)
    except ThemeError:
        tmp.unlink(missing_ok=True)
        raise
    except (OSError, ValueError) as exc:
        tmp.unlink(missing_ok=True)
        raise ThemeError(f"No se pudo guardar el tema: {exc}.") from exc


def import_theme(path):
    """Lee y valida un archivo .lnstyle (JSON o ZIP) con límites de tamaño y seguridad. Lanza siempre ThemeError."""
    # Nunca se cargan fuentes ni rutas locales desde el paquete; solo el nombre de familia para resolver en este equipo.
    path = Path(path)
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_PACKAGE_BYTES + 1)
    except OSError as exc:
        raise ThemeError(f"No se pudo leer el archivo de tema: {exc}.") from exc

    if len(raw) > MAX_PACKAGE_BYTES:
        raise ThemeError("El archivo de tema supera el tamaño máximo permitido de 4 MB.")

    preview = b""
    if raw.startswith(_ZIP_MAGICS):
        try:
            z = zipfile.ZipFile(io.BytesIO(raw))
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
            raise ThemeError(f"El paquete de tema ZIP está dañado: {exc}.") from exc
        with z:
            entries = {}
            seen = set()
            declared_total = 0
            read_total = 0
            for info in z.infolist():
                name = info.filename
                if name in seen:
                    raise ThemeError(f"El paquete de tema contiene entradas repetidas: «{name}».")
                seen.add(name)
                if name not in _ALLOWED_ENTRIES:
                    raise ThemeError(f"Archivo no permitido dentro del paquete de tema: «{name}».")
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    # BZIP2 y LZMA se expanden enteros en memoria antes de poder cortar la lectura
                    raise ThemeError(f"Compresión no permitida en el paquete de tema: «{name}».")
                if info.file_size < 0 or info.file_size > MAX_PACKAGE_BYTES:
                    raise ThemeError("Un archivo del paquete de tema supera el tamaño máximo permitido.")
                declared_total += info.file_size
                if declared_total > MAX_PACKAGE_BYTES:
                    raise ThemeError("El contenido descomprimido del paquete supera el límite de 4 MB.")
                try:
                    with z.open(info) as member:
                        chunk = member.read(MAX_PACKAGE_BYTES - read_total + 1)
                except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, RuntimeError, OSError) as exc:
                    raise ThemeError(f"No se pudo leer «{name}» del paquete de tema: {exc}.") from exc
                read_total += len(chunk)
                if read_total > MAX_PACKAGE_BYTES:
                    raise ThemeError("El contenido real del paquete supera el límite de 4 MB.")
                entries[name] = chunk
        if "tema.json" not in entries:
            raise ThemeError("Al paquete de tema le falta «tema.json».")
        data = _loads_strict(entries["tema.json"])
        if "separador.svg" in entries:
            try:
                svg_text = entries["separador.svg"].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ThemeError("El archivo «separador.svg» no es UTF-8 válido.") from exc
            safe_icon(svg_text)
            blocks = data.get("blocks")
            if blocks is None:
                blocks = {}
                data["blocks"] = blocks
            if not isinstance(blocks, dict):
                raise ThemeError("La sección «blocks» debe ser un objeto JSON.")
            blocks["separator_icon"] = svg_text
        if "muestra.png" in entries:
            preview = entries["muestra.png"]
            if not preview.startswith(_PNG_MAGIC):
                raise ThemeError("El archivo «muestra.png» no es una imagen PNG válida.")
    else:
        data = _loads_strict(raw)

    theme = theme_from_dict(data)
    return ImportedTheme(theme=theme, missing_fonts=missing_fonts(theme), preview=preview)
