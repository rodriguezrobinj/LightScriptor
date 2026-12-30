"""El sonido, fragmento a fragmento, en una carpeta: lo ya grabado no se vuelve a pedir, así que cancelar, cerrar o cambiar un párrafo solo
cuesta lo que falta. Un capítulo es la suma de los suyos, con la hora de cada uno."""
import array
import contextlib
import dataclasses
import hashlib
import os
import sys
import tempfile
import wave
from pathlib import Path

from .script import NARRATOR

RATE = 22050  # muestras por segundo de lo que se entrega: lo que dan las voces de Windows y las medianas de Piper
SPEED = 14.5  # letras por segundo de una lectura normal, para calcular sin grabar


@dataclasses.dataclass
class Chapter:
    title: str
    fragments: list


def _voice(fragment, cast):
    """(voz, velocidad, tono) de un fragmento: las de quien habla, o las del narrador si no tiene."""
    mine = cast.get(fragment.who) or {}
    base = cast.get(NARRATOR) or {}
    chosen = mine if mine.get("voice") else base | {k: v for k, v in mine.items() if k != "voice"}
    return chosen.get("voice") or "", chosen.get("rate", 1.0), chosen.get("pitch", 0)


def kept(folder, fragment, cast):
    """El WAV de un fragmento con su voz de ahora; existe si ya se grabó. Otra voz, otra velocidad u otro texto son otro archivo."""
    voice, rate, pitch = _voice(fragment, cast)
    # de una voz de Piper cuenta su archivo, no dónde está
    name = voice if voice.startswith("windows:") else "piper:" + Path(voice.partition(":")[2]).name
    return Path(folder) / (hashlib.sha1(repr((name, rate, pitch, fragment.text)).encode()).hexdigest()[:24] + ".wav")


def ready(folder, chapter, cast):
    """Cuántos fragmentos de un capítulo están grabados."""
    return sum(kept(folder, f, cast).is_file() for f in chapter.fragments)


def estimate(chapter, cast):
    """Segundos que durará, sin grabarlo."""
    return sum(len(f.text) / SPEED / _voice(f, cast)[1] + f.pause for f in chapter.fragments)


def _samples(path):
    """Las muestras de un WAV en mono y a RATE."""
    with wave.open(str(path), "rb") as w:
        data = array.array("h", w.readframes(w.getnframes()))
        rate, channels = w.getframerate(), w.getnchannels()
    if sys.byteorder == "big":
        data.byteswap()
    if channels > 1:
        data = data[::channels]
    if rate == RATE or not data:
        return data
    step, last = rate / RATE, len(data) - 1  # de Piper a 16 000: en línea recta entre dos muestras, que en voz no se oye
    out = array.array("h", bytes(2 * int(len(data) / step)))
    for n in range(len(out)):
        at = n * step
        k = int(at)
        a = data[k]
        out[n] = int(a + (data[min(k + 1, last)] - a) * (at - k))
    return out


def record(folder, chapter, cast, read, progress=None, stop=lambda: False):
    """Graba lo que falta de un capítulo. read: el de voices.synthesise. Devuelve cuántos fragmentos grabó."""
    folder, made = Path(folder), 0
    folder.mkdir(parents=True, exist_ok=True)
    for n, fragment in enumerate(chapter.fragments, 1):
        target = kept(folder, fragment, cast)
        if not target.is_file():
            if stop():
                break
            part = target.with_name(f"{target.name}.{os.getpid()}.tmp")  # entero o no está
            try:
                read(fragment.text, part, *_voice(fragment, cast))
                os.replace(part, target)
            finally:
                part.unlink(missing_ok=True)
            made += 1
        if progress:
            progress(n, len(chapter.fragments))
    return made


def join(folder, chapter, cast, out):
    """Un capítulo ya grabado en un solo WAV. Devuelve [(párrafo, segundo en que empieza, segundo en que acaba)] en orden."""
    times, frames = [], 0
    part = Path(f"{out}.tmp")
    with contextlib.closing(wave.open(str(part), "wb")) as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        for fragment in chapter.fragments:
            data = _samples(kept(folder, fragment, cast))
            start, frames = frames, frames + len(data)
            if times and times[-1][0] == fragment.block:  # un párrafo de varios fragmentos: de donde empieza a donde acaba
                times[-1][2] = frames / RATE
            else:
                times.append([fragment.block, start / RATE, frames / RATE])
            silence = int(fragment.pause * RATE)
            if sys.byteorder == "big":
                data.byteswap()
            w.writeframes(data.tobytes() + bytes(2 * silence))
            frames += silence
    os.replace(part, out)
    return [tuple(t) for t in times]


def make(folder, chapters, cast, read, out_dir=None, progress=None, stop=lambda: False):
    """Graba lo que falte de chapters y los monta en out_dir (una carpeta temporal del sistema si no se da). [(título, WAV, horas)], o None
    si se para antes de acabar: lo grabado se queda."""
    total, before = sum(len(c.fragments) for c in chapters), 0
    for chapter in chapters:
        record(folder, chapter, cast, read, (lambda n, _, before=before: progress(before + n, total)) if progress else None, stop)
        if stop():
            return None
        before += len(chapter.fragments)
    out_dir = Path(out_dir or tempfile.mkdtemp(prefix="lnepub-audio-"))
    out = []
    for n, chapter in enumerate(chapters, 1):
        target = out_dir / f"{n:03}.wav"
        out.append((chapter.title, target, join(folder, chapter, cast, target)))
    return out


def seconds(path):
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def prune(folder, chapters, cast):
    """Borra lo grabado que el libro ya no usa. Devuelve cuántos archivos."""
    used = {kept(folder, f, cast).name for c in chapters for f in c.fragments}
    gone = [p for p in Path(folder).glob("*.wav") if p.name not in used]
    for path in gone:
        with contextlib.suppress(OSError):
            path.unlink()
    return len(gone)
