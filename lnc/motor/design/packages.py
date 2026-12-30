"""Exportación e importación segura de paquetes de tema (.lnstyle en JSON o ZIP)."""

import base64
import io
import json
import os
from pathlib import Path
from typing import NamedTuple
import zipfile
import zlib

from .reference import BANDS, MARKS, SHEETS
from .tokens import DesignTheme, ThemeError, missing_fonts, safe_icon, theme_from_dict, theme_to_dict

MAX_PACKAGE_BYTES = 8 * 1024 * 1024  # 8 MB máximo: evita bombas ZIP y da cabida a fondos y bandas de modelos importados
_LIMIT_MB = MAX_PACKAGE_BYTES // (1024 * 1024)
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_REF_IMAGE_ROLES = SHEETS + MARKS + BANDS
_REF_IMAGE_ENTRIES = {f"ref/{role}.png": role for role in _REF_IMAGE_ROLES}
_ALLOWED_ENTRIES = frozenset({"tema.json", "separador.svg", "muestra.png", *_REF_IMAGE_ENTRIES})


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


def _extract_reference_images(data):
    """Saca los PNG en base64 de data['reference'] como {ref/<rol>.png: bytes} sin modificar data todavía."""
    ref = data.get("reference")
    if not isinstance(ref, dict):
        return {}
    out = {}
    for role in _REF_IMAGE_ROLES:
        row = ref.get(role)
        if isinstance(row, dict) and isinstance(row.get("image"), str) and row["image"]:
            try:
                png = base64.b64decode(row["image"], validate=True)
            except ValueError as exc:
                raise ThemeError(f"La imagen de «{role}» en la referencia no es válida.") from exc
            if not png.startswith(_PNG_MAGIC):
                raise ThemeError(f"La imagen de «{role}» en la referencia debe ser PNG.")
            out[f"ref/{role}.png"] = png
    return out


def export_theme(theme, path, preview=b""):
    """Guarda un tema en path (.lnstyle) de forma atómica: JSON legible si no hay icono, muestra ni imágenes de
    referencia, o ZIP con tema.json, separador.svg, muestra.png y ref/<rol>.png. Nunca se empaquetan fuentes ni rutas."""
    # Nunca se empaquetan fuentes (.ttf/.otf) ni rutas locales (*_file): evita redistribuir licencias y atar el tema al equipo.
    path = Path(path)
    if preview:
        if not isinstance(preview, (bytes, bytearray)) or not bytes(preview).startswith(_PNG_MAGIC):
            raise ThemeError("La muestra del tema debe ser una imagen PNG válida.")
        if len(preview) > MAX_PACKAGE_BYTES:
            raise ThemeError(f"La muestra del tema supera el tamaño máximo de {_LIMIT_MB} MB.")
    data = theme_to_dict(theme)
    icon = theme.blocks.separator_icon
    if icon:
        safe_icon(icon)
    ref_images = _extract_reference_images(data)

    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not icon and not preview and not ref_images:
            payload = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
            if len(payload) > MAX_PACKAGE_BYTES:
                raise ThemeError(f"El archivo de tema supera el tamaño máximo permitido de {_LIMIT_MB} MB.")
            tmp.write_bytes(payload)
        else:
            if icon:
                # El icono va como separador.svg dentro del paquete ZIP para no duplicarlo en tema.json.
                data["blocks"]["separator_icon"] = ""
            for entry_name in ref_images:
                data["reference"][_REF_IMAGE_ENTRIES[entry_name]].pop("image", None)
            json_bytes = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
            icon_bytes = icon.encode("utf-8") if icon else b""
            preview_bytes = bytes(preview) if preview else b""
            total = len(json_bytes) + len(icon_bytes) + len(preview_bytes) + sum(map(len, ref_images.values()))
            if total > MAX_PACKAGE_BYTES:
                raise ThemeError(f"El paquete de tema supera el tamaño máximo permitido de {_LIMIT_MB} MB.")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("tema.json", json_bytes)
                if icon_bytes:
                    z.writestr("separador.svg", icon_bytes)
                if preview_bytes:
                    z.writestr("muestra.png", preview_bytes)
                for entry_name, png in ref_images.items():
                    z.writestr(entry_name, png)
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
        raise ThemeError(f"El archivo de tema supera el tamaño máximo permitido de {_LIMIT_MB} MB.")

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
                    raise ThemeError(f"El contenido descomprimido del paquete supera el límite de {_LIMIT_MB} MB.")
                try:
                    with z.open(info) as member:
                        chunk = member.read(MAX_PACKAGE_BYTES - read_total + 1)
                except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, RuntimeError, OSError) as exc:
                    raise ThemeError(f"No se pudo leer «{name}» del paquete de tema: {exc}.") from exc
                read_total += len(chunk)
                if read_total > MAX_PACKAGE_BYTES:
                    raise ThemeError(f"El contenido real del paquete supera el límite de {_LIMIT_MB} MB.")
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
        ref_entries = [name for name in entries if name in _REF_IMAGE_ENTRIES]
        if ref_entries:
            ref = data.get("reference")
            if not isinstance(ref, dict):
                raise ThemeError("La sección «reference» debe ser un objeto JSON.")
            for name in ref_entries:
                png = entries[name]
                if not png.startswith(_PNG_MAGIC):
                    raise ThemeError(f"El archivo «{name}» no es una imagen PNG válida.")
                role = _REF_IMAGE_ENTRIES[name]
                row = ref.get(role)
                if not isinstance(row, dict):
                    raise ThemeError(f"Falta la sección «{role}» en «reference» para «{name}».")
                if row.get("image"):
                    raise ThemeError(f"Imagen duplicada en «reference.{role}».")
                row["image"] = base64.b64encode(png).decode("ascii")
    else:
        data = _loads_strict(raw)

    theme = theme_from_dict(data)
    return ImportedTheme(theme=theme, missing_fonts=missing_fonts(theme), preview=preview)
