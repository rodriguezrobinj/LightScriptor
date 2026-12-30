"""Instantáneas portátiles de la fuente, la revisión y los recursos gestionados por LightScriptor."""
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zipfile

from lnc.motor import convert
from lnc.motor.convert.markup import PICTURE
from lnc.motor.series.files import fingerprint, identity, review_path
from lnc.util import sidefiles

STAGES = ("Importado", "En traducción", "En revisión", "Maquetación", "Validado", "Publicado")
SOURCES = (".pdf", ".epub", ".docx", ".doc") + convert.TEXT_EXTS + convert.MOBI_EXTS + convert.FB2_EXTS
MAX_TOTAL = 2 * 1024**3
FORMAT = "lightscriptor-project-1"


def _replace(value, mapping):
    if isinstance(value, dict):
        return {k: _replace(v, mapping) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace(v, mapping) for v in value]
    if isinstance(value, str):
        return mapping.get(value, value)
    return value


def pack(source, target):
    source, target = Path(source), Path(target)
    state = json.loads(review_path(source).read_text(encoding="utf-8"))
    if state.get("source_id") and state["source_id"] != identity(source):
        raise ValueError("El original cambió desde que se abrió. Vuelve a abrirlo antes de empaquetar.")
    state.pop("epub_output", None)
    folder = source.is_dir()
    files = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() in convert.TEXT_EXTS
                   and not p.is_symlink()) if folder else [source]
    if not files or any(p.suffix.lower() not in SOURCES for p in files):
        raise ValueError("No se encontraron originales compatibles.")
    assets = {}
    paths = set(_strings(state))
    embedded = {m[2] for value in paths for m in PICTURE.finditer(value)}
    paths.update(str(sidefiles.images() / name) for name in embedded)
    for kind, root in (("images", sidefiles.images()), ("extras", sidefiles.extra_files())):
        for value in paths:
            if not value.startswith(str(root) + os.sep):
                continue
            path = Path(value)
            if path.parent == root and re.fullmatch(r"[a-f0-9]{16}\.[a-zA-Z0-9_-]{1,10}", path.name):
                if not path.is_file() or path.is_symlink():
                    raise ValueError(f"No se encontró el recurso {path.name}.")
                assets[value] = kind + "/" + path.name
    record = {"format": FORMAT, "folder": folder, "name": source.name, "review": _replace(state, assets)}
    payload = json.dumps(record, ensure_ascii=False).encode()
    if len(payload) > 64 * 1024**2 or len(payload) + sum(p.stat().st_size for p in files + list(map(Path, assets))) > MAX_TOTAL:
        raise ValueError("El proyecto excede el límite de 2 GiB o la revisión supera 64 MiB.")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        out = Path(tmp) / "project.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("project.json", payload)
            for path in files:
                archive.write(path, "source/" + path.name)
            for path, key in assets.items():
                archive.write(path, key)
        os.replace(out, target)
    return str(target)


def _strings(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def _name(name):
    if (not isinstance(name, str) or not name or name.endswith((" ", ".")) or
            re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or os.path.isreserved(name)):
        raise ValueError("Nombre de archivo no válido en el proyecto.")
    return name


def unpack(path, parent):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if (len(names) > 20000 or len(set(n.casefold() for n in names)) != len(names)
                or sum(i.file_size for i in archive.infolist()) > MAX_TOTAL or "project.json" not in names
                or archive.getinfo("project.json").file_size > 64 * 1024**2):
            raise ValueError("Proyecto demasiado grande, duplicado o incompleto.")
        record = json.loads(archive.read("project.json"))
        if not isinstance(record, dict) or record.get("format") != FORMAT or not isinstance(record.get("review"), dict):
            raise ValueError("Formato de proyecto desconocido.")
        name, folder, state = _name(record.get("name")), record.get("folder") is True, record["review"]
        originals = [n for n in names if n.startswith("source/")]
        if not originals or (not folder and originals != ["source/" + name]):
            raise ValueError("Falta el original del proyecto.")
        dest = Path(tempfile.mkdtemp(prefix="LightScriptor-", dir=parent))
        try:
            source = dest / name
            if folder:
                source.mkdir()
            for n in originals:
                filename = _name(n[7:])
                if Path(filename).suffix.lower() not in (convert.TEXT_EXTS if folder else SOURCES):
                    raise ValueError("Tipo de original no admitido.")
                with archive.open(n) as reader, ((source / filename) if folder else source).open("xb") as writer:
                    shutil.copyfileobj(reader, writer)
            if state.get("source_id") and state["source_id"] != identity(source):
                raise ValueError("El original no corresponde a la revisión.")
            mapping = {}
            for key in names:
                if key == "project.json" or key.startswith("source/"):
                    continue
                if not re.fullmatch(r"(images|extras)/[a-f0-9]{16}\.[a-zA-Z0-9_-]{1,10}", key):
                    raise ValueError("Recurso desconocido.")
                store = sidefiles.store_image if key.startswith("images/") else sidefiles.store_extra
                mapping[key] = str(store(archive.read(key), Path(key).suffix))
            state = _replace(state, mapping)
            state.pop("epub_output", None)
            state["pdf"] = fingerprint(source)
            sidefiles.write_json(review_path(source), state)
            return str(source)
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            raise
