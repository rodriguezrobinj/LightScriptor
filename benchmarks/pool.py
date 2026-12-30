"""Los casos se ejecutan en procesos aparte: uno que se cuelga, se cae o se come la memoria solo pierde su caso."""
import multiprocessing as mp
import os
import shutil
import sys
import tempfile
import time
from collections import deque
from multiprocessing.connection import wait
from pathlib import Path

import psutil

from benchmarks.core import CANCELLED, FAILED, GENERATOR_VERSION, case_id


def sandbox(folder, engine_root):
    """Prepara este proceso: los datos de la aplicación en una carpeta propia, sin red y con el código de engine_root."""
    folder = Path(folder)
    for var in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
        place = folder / var.lower()
        place.mkdir(parents=True, exist_ok=True)
        os.environ[var] = str(place)
    tempfile.tempdir = None
    os.environ["LNC_SIN_CHROMIUM"] = "1"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(engine_root))
    import socket

    def refuse(*args, **kwargs):
        raise AssertionError("el laboratorio no sale a la red")
    socket.socket.connect = refuse
    import logging
    logging.getLogger().addHandler(logging.NullHandler())
    import pymupdf
    pymupdf.TOOLS.mupdf_display_errors(False)  # los PDF rotos a propósito llenan la consola
    pymupdf.TOOLS.mupdf_display_warnings(False)
    import lnc
    assert Path(lnc.__file__).is_relative_to(Path(engine_root).resolve()), lnc.__file__
    from lnc.util import sidefiles
    sidefiles.SETTINGS = folder / "ajustes.json"


def _worker(pipe, folder, engine_root):
    sandbox(folder, engine_root)
    from benchmarks import core
    core.load()
    me, count = psutil.Process(), 0
    while (job := pipe.recv()) is not None:
        key, seed, n = job
        count += 1
        place = Path(folder) / f"caso-{count}"
        place.mkdir(parents=True)
        result, files = core.execute(core.FAMILIES[key], seed, n, place)
        info = me.memory_info()
        result["rss_mb"] = round(info.rss / 1e6, 1)
        result["peak_mb"] = round(getattr(info, "peak_wset", info.rss) / 1e6, 1)
        shutil.rmtree(place, ignore_errors=True)
        pipe.send((result, files))
    pipe.close()


class _Slot:
    def __init__(self, folder, engine_root):
        self.folder = tempfile.mkdtemp(prefix="proceso-", dir=folder)
        self.pipe, child = mp.get_context("spawn").Pipe()
        self.process = mp.get_context("spawn").Process(target=_worker, args=(child, self.folder, str(engine_root)), daemon=True)
        self.process.start()
        child.close()
        self.job, self.since, self.done = None, 0.0, 0

    def give(self, job):
        self.job, self.since = job, time.monotonic()
        self.pipe.send(job)

    def memory(self):
        try:
            me = psutil.Process(self.process.pid)
            return sum(p.memory_info().rss for p in [me, *me.children(recursive=True)]) / 1e6
        except psutil.Error:
            return 0.0

    def close(self, kill=False):
        try:
            if kill:
                for child in psutil.Process(self.process.pid).children(recursive=True):
                    child.kill()
                self.process.kill()
            else:
                self.pipe.send(None)
        except (OSError, psutil.Error):
            pass
        self.process.join(10)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(5)
        self.pipe.close()
        shutil.rmtree(self.folder, ignore_errors=True)


def _lost(job, why, seconds, status=FAILED):
    from benchmarks.core import FAMILIES
    fam = FAMILIES[job[0]]
    return {"id": case_id(fam, job[1], job[2]), "engine": fam.engine, "family": fam.name, "difficulty": fam.difficulty,
            "lang": fam.lang, "seed": job[1], "n": job[2], "generator": GENERATOR_VERSION,
            "healthy": fam.difficulty == "control", "transforms": [], "signature": "", "digest": "", "status": status,
            "reason": why, "checks": 0 if status == CANCELLED else 1, "counts": {}, "values": {},
            "failed": [] if status == CANCELLED else [
                {"name": "acaba dentro de los límites", "ok": False, "expected": "", "got": why, "critical": False}],
            "engine_s": round(seconds, 2), "total_s": round(seconds, 2), "rss_mb": 0.0, "peak_mb": 0.0}


RECYCLE = 400  # casos por proceso: lo que MuPDF y las cachés acumulan no llega a parecer una fuga del caso


def run(jobs, folder, engine_root, *, workers=2, case_timeout=120, memory_mb=1500, temp_mb=2000, time_limit=0, on_result):
    """Ejecuta los trabajos y llama a on_result(resultado, archivos). Devuelve (trabajos sin hacer, motivo)."""
    queue, slots, start, looked = deque(jobs), [], time.monotonic(), time.monotonic()
    reason, left = "", []
    try:
        while queue or any(s.job for s in slots):
            now = time.monotonic()
            if not reason and time_limit and now - start > time_limit:
                reason = f"se acabó el tiempo ({time_limit} s)"
            if reason and queue:  # los que están en marcha acaban
                left, queue = list(queue), deque()
            while queue and sum(1 for s in slots if s.job) < workers:
                slot = next((s for s in slots if not s.job), None)
                if slot is None:
                    slots.append(slot := _Slot(folder, engine_root))
                slot.give(queue.popleft())
            busy = [s for s in slots if s.job]
            ready = wait([s.pipe for s in busy], timeout=0.5) if busy else []
            for slot in busy:
                lost = ""
                if slot.pipe in ready:
                    try:
                        result, files = slot.pipe.recv()
                    except (EOFError, OSError):
                        slot.process.join(2)
                        lost = f"el proceso se cayó (código {slot.process.exitcode})"
                    else:
                        slot.job = None
                        slot.done += 1
                        on_result(result, files)
                        if slot.done >= RECYCLE:
                            slot.close()
                            slots.remove(slot)
                        continue
                elif time.monotonic() - slot.since > case_timeout:
                    lost = f"pasó de {case_timeout} s"
                elif time.monotonic() - looked > 1 and slot.memory() > memory_mb:
                    lost = f"pasó de {memory_mb} MB"
                if lost:
                    job, seconds = slot.job, time.monotonic() - slot.since
                    slot.close(kill=True)
                    slots.remove(slot)
                    on_result(_lost(job, lost, seconds), {})
            if time.monotonic() - looked > 1:
                looked = time.monotonic()
                if not reason and shutil.disk_usage(folder).free < 3e9:
                    reason = "quedan menos de 3 GB en el disco"
                elif not reason and int(now - start) % 15 == 0 and _size(folder) > temp_mb * 1e6:
                    reason = f"los temporales pasaron de {temp_mb} MB"
    except KeyboardInterrupt:
        reason = "cancelado por el usuario"
        for slot in slots:
            if slot.job:
                on_result(_lost(slot.job, reason, 0, CANCELLED), {})
        for slot in slots:
            slot.close(kill=True)
        return list(queue), reason
    for slot in slots:
        slot.close()
    return left, reason


def _size(folder):
    total = 0
    for root, _, names in os.walk(folder):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total
