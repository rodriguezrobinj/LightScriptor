"""Órdenes del puente (spec, tabla «Órdenes»): cada una recibe (bridge, id de la petición, args) y devuelve su
resultado; los errores para quien usa la app son UserError en español."""

import base64
import contextlib
import json
import os
import sys
from pathlib import Path

import pymupdf

from lnc import ROOT
from lnc.motor import convert
from lnc.sesion.conversion import _analyze, _write_checked
from lnc.sesion.lock import BookLock
from lnc.sesion.paths import OUT_NAMES, RECENT, _epub_name, _thumb_path, out_name
from lnc.sesion.rows import KEYS, KIND_TAG
from lnc.sesion.session import Session
from lnc.util import sidefiles
from lnc.util.row_colors import KINDS

from .server import UserError

COVER_KINDS = ("page", "file", "image", "text")
JOB_ORDERS = frozenset({"abrir", "generar"})


def _settings():
    """ajustes.json tal cual lo dejó la ventana; roto o ausente, vacío."""
    try:
        settings = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def _remember(path):
    """El libro, primero en los recientes de las dos apps. Se lee justo antes de escribir: la ventana puede
    haber guardado los suyos mientras tanto."""
    settings = _settings()
    raw_recent = settings.get("recent")
    recent = [p for p in (raw_recent if isinstance(raw_recent, list) else ()) if isinstance(p, str) and p != str(path)]
    keep = settings.get("recent_max", RECENT)
    limit = keep if isinstance(keep, int) and not isinstance(keep, bool) else RECENT
    settings["recent"] = [str(path)] + recent[:max(1, limit) - 1]
    settings["folder"] = str(Path(path).parent)
    with contextlib.suppress(OSError, ValueError):  # sin poder escribir los ajustes (o con \ud800), se abre igual
        sidefiles.write_json(sidefiles.SETTINGS, settings)


def _out(session, settings):
    """Ruta que propone «Generar EPUB…», como App.generate: la carpeta de salida o la del libro."""
    folder = settings.get("out_folder") or ""
    folder = Path(folder) if isinstance(folder, str) and folder and Path(folder).is_dir() else session.pdf.parent
    name = out_name(session.pdf, session.fields, settings.get("out_name", OUT_NAMES[0]))
    return str(folder / _epub_name(name, session.fields["kepub"]))


def _book(session, settings):
    return {"ruta": str(session.pdf), "datos": dict(session.fields), "portada": session.data.get("cover"),
            "filas": session.row_list(), "movida": bool(session.restored.moved), "avisos": session.pop_notes(),
            "salida": _out(session, settings)}


def abrir(bridge, rid, args):
    raw = args["ruta"]
    if not isinstance(raw, str) or not raw.strip():
        raise UserError("La ruta del archivo no es válida.")
    path = Path(raw).resolve()
    if not path.is_file() and not path.is_dir():
        raise UserError(f"No se encuentra el archivo:\n{path}")
    settings = _settings()
    with bridge.state:
        lock = BookLock(path)
        same = bridge.book_lock is not None and bridge.book_lock.file == lock.file
        notes = bridge.close_book() if same else []  # el mismo libro: se suelta antes de volver a tomarlo
        if not lock.acquire():
            raise UserError("El libro está abierto en LightScriptor clásico.")
        notes += bridge.close_book()  # otro libro: el anterior se cierra solo si el nuevo está libre
    try:
        book, _twins, _report, _memos, shown = bridge.run_job(
            rid, _analyze, (str(path), settings.get("echoes") is True),
        )
        session = Session(path, book, settings)
        doc = convert.open_pdf(path, shown["jpx"] if shown else None, memory=True,
                               preview=shown.get("docx") if shown else None)
    except BaseException:
        lock.release()
        raise
    with bridge.state:
        bridge.session, bridge.book_lock = session, lock
        with bridge.pages:
            bridge.doc = doc
            pages = len(doc) if doc is not None else 0
        result = _book(session, settings)
    result["paginas"] = pages
    result["avisos"] = notes + result["avisos"]
    _remember(path)
    return result


def pagina(bridge, rid, args):
    try:
        n = int(args.get("n", 0))
        width = max(50, min(int(args.get("ancho", 800)), 4000))
    except (TypeError, ValueError) as e:
        raise UserError("El número o ancho de página no es válido.") from e
    with bridge.pages:
        if bridge.doc is None:
            raise UserError("No hay ningún libro abierto.")
        if not 1 <= n <= len(bridge.doc):
            raise UserError("Esa página no existe.")
        page = bridge.doc[n - 1]
        zoom = width / (page.rect.width or 595)
        png = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
    return {"png": base64.b64encode(png).decode("ascii")}


def _rows(bridge, change):
    """Aplica change(session) y devuelve las filas que cambiaron, también los minutos de lectura de las demás."""
    with bridge.state:
        session = bridge.need_session()
        before = {row["item"]: row for row in session.row_list()}
        if change(session):
            bridge.autosave()
        return {"filas": [row for row in session.row_list() if before.get(row["item"]) != row]}


def fila(bridge, rid, args):
    item = str(args["item"])
    if args.get("tipo") is not None:
        return _rows(bridge, lambda s: s.set_kind(item, str(args["tipo"])))
    if args.get("atajo") is not None:
        return _rows(bridge, lambda s: s.shortcut(item, str(args["atajo"])))
    return _rows(bridge, lambda s: s.click(item))


def renombrar(bridge, rid, args):
    item, title = str(args["item"]), str(args["titulo"])
    return _rows(bridge, lambda s: s.rename(item, title))


def deshacer(bridge, rid, args):
    return _rows(bridge, lambda s: s.undo())


def datos(bridge, rid, args):
    fields, cover = args.get("campos", {}), args.get("portada")
    if not isinstance(fields, dict):
        raise UserError("Los datos del libro no son válidos.")
    with bridge.state:
        session = bridge.need_session()
        if cover is not None:
            if not (isinstance(cover, list) and len(cover) == 2 and cover[0] in COVER_KINDS):
                raise UserError("La portada elegida no es válida.")
            if cover[0] == "file" and not Path(str(cover[1])).is_file():
                raise UserError(f"No se encuentra la imagen:\n{cover[1]}")
            session.data["cover"] = cover
        session.set_fields(fields)
        bridge.autosave()
        settings = _settings()
        return {"datos": dict(session.fields), "portada": session.data.get("cover"), "avisos": session.pop_notes(),
                "salida": _out(session, settings)}


def guardar(bridge, rid, args):
    with bridge.state:
        bridge.need_session().save()
        if bridge.saver:
            bridge.saver.cancel()
            bridge.saver = None
    return {}


def generar(bridge, rid, args):
    with bridge.state:
        session = bridge.need_session()
        out = _epub_name(str(args.get("salida") or _out(session, _settings())), session.fields["kepub"])
        session.check_out(out)
        chapters, removed, options = session.output()
        book = session.book
    try:
        problems = bridge.run_job(rid, _write_checked, (book, chapters, out, removed, options))
    except BaseException:
        with contextlib.suppress(OSError):  # a medio escribir, como partial en App.run
            os.remove(convert.partial_path(out))
        raise
    with bridge.state:
        session.generated(problems)
        return {"ruta": out, "problemas": list(problems), "avisos": session.pop_notes()}


def cancelar(bridge, rid, args):
    target = args["id"]
    with bridge.jobs_lock:
        job = bridge.jobs.get(target) if isinstance(target, (int, str)) and not isinstance(target, bool) else None
        if job is not None and getattr(job, "finished", False):
            job = None  # ya terminó: lo hecho se queda
        elif job is not None:
            job.cancelled = True  # bajo el candado: run_job lo ve antes de dar el trabajo por hecho
    if job:
        job.cancel()
    return {"cancelado": job is not None}


def recientes(bridge, rid, args):
    books = []
    recent = _settings().get("recent")
    for path in recent if isinstance(recent, list) else ():
        if not isinstance(path, str) or not Path(path).exists():
            continue
        thumb = _thumb_path(path)
        picture = None
        if thumb.is_file():
            with contextlib.suppress(OSError):
                picture = base64.b64encode(thumb.read_bytes()).decode("ascii")
        books.append({"ruta": path, "nombre": Path(path).name, "miniatura": picture})
    return {"libros": books}


def opciones(bridge, rid, args):
    return {"colores": {"claro": KINDS[False], "oscuro": KINDS[True]}, "etiquetas": KIND_TAG, "atajos": KEYS}


def clasica(bridge, rid, args):
    """Suelta el libro para la app clásica; Flutter la lanza con este comando y la ruta del libro."""
    with bridge.state:
        with bridge.jobs_lock:
            if bridge.jobs:
                raise UserError("Espera a que termine el trabajo en curso.")
        if bridge.session:
            bridge.session.save()  # si no se puede guardar, se avisa y el libro conserva el candado
        bridge.close_book(save=False)
    if getattr(sys, "frozen", False):
        return {"comando": [sys.executable]}
    return {"comando": [sys.executable, str(ROOT / "main.py")]}


ORDERS = {"abrir": abrir, "pagina": pagina, "fila": fila, "renombrar": renombrar, "deshacer": deshacer,
          "datos": datos, "guardar": guardar, "generar": generar, "cancelar": cancelar, "recientes": recientes,
          "opciones": opciones, "clasica": clasica}
