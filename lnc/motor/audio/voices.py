"""Los motores de voz: la de Windows (System.Speech) y Piper, que se instala aparte. Los dos leen en el equipo y dejan un WAV por
fragmento. Ninguno sale a la red."""
import base64
import contextlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import wave
from functools import cache
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from lnc.motor.convert.model import BookError
from lnc.util.system import HOME, NO_WINDOW
from lnc.util.system import disk_reason

LOG = logging.getLogger("audio")
ENGINES = {"windows": "Voces de Windows", "piper": "Piper"}
PIPER_TIP = ("Piper se instala aparte: descomprime «piper_windows_amd64.zip» de github.com/rhasspy/piper en una carpeta, pon las voces "
             "(.onnx y su .onnx.json, de huggingface.co/rhasspy/piper-voices) en otra dentro de ella, y elígela aquí.")
PATIENCE = 180  # segundos sin una respuesta tras los que se da por colgado
POWERSHELL = str(HOME / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
SPEECH = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
"""
LIST = SPEECH + r"""
ConvertTo-Json -Compress -InputObject @($s.GetInstalledVoices() | Where-Object { $_.Enabled } |
  ForEach-Object { @{name=$_.VoiceInfo.Name; lang=$_.VoiceInfo.Culture.Name} })
"""
READ = SPEECH + r"""
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(22050, 'Sixteen', 'Mono')
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $j = $line | ConvertFrom-Json
  try { $s.SelectVoice($j.voice); $s.SetOutputToWaveFile($j.out, $f); $s.SpeakSsml($j.ssml); $s.SetOutputToNull(); [Console]::Out.WriteLine('ok') }
  catch { $s.SetOutputToNull(); [Console]::Out.WriteLine('no ' + $_.Exception.Message.Replace("`n", ' ')) }
}
"""


class VoiceError(BookError):
    """Lo que falló al leer, dicho para la persona."""


def _powershell(script):
    return [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16-le")).decode("ascii")]


@cache
def _windows():
    if os.name != "nt":
        return ()
    try:
        out = subprocess.run(_powershell(LIST), capture_output=True, timeout=30, creationflags=NO_WINDOW, check=True).stdout
        return tuple((f"windows:{v['name']}", v["name"], v["lang"]) for v in json.loads(out.decode("utf-8-sig")))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        LOG.warning("No se pudieron leer las voces de Windows", exc_info=True)
        return ()


def find_piper(folder=""):
    """El programa piper de folder, o el del PATH. None si no está."""
    names = ("piper.exe", "piper") if os.name == "nt" else ("piper",)
    for base in ((Path(folder), Path(folder) / "piper") if folder else ()):
        found = next((base / n for n in names if (base / n).is_file()), None)
        if found:
            return str(found)
    return shutil.which("piper")


def piper_voices(folder):
    """[(id, nombre, idioma)] de los .onnx de folder que traen su .json; uno con varias personas da una voz por cada una."""
    out = []
    for model in sorted(Path(folder).rglob("*.onnx")) if folder and Path(folder).is_dir() else ():
        try:
            about = json.loads(Path(f"{model}.json").read_text(encoding="utf-8"))
            lang = str(about.get("language", {}).get("code") or about["espeak"]["voice"]).replace("_", "-")
            people = about.get("speaker_id_map") or {}
        except (OSError, ValueError, KeyError, AttributeError):
            continue
        name = model.stem.partition("-")[2] or model.stem
        out += [(f"piper:{model}#{n}", f"{name} · {who}", lang) for who, n in people.items()] if len(people) > 1 else [(f"piper:{model}", name, lang)]
    return out


def voices(folder=""):
    """[(id, nombre, idioma)] de todas las que hay. folder: la carpeta de Piper."""
    return [*_windows(), *(piper_voices(folder) if find_piper(folder) else ())]


def _ssml(voice, lang, text, rate, pitch):
    # quoteattr/escape: el texto es del libro
    return (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang={quoteattr(lang)}><voice name={quoteattr(voice)}>'
            f'<prosody rate="{round((rate - 1) * 100):+d}%" pitch="{pitch * 5:+.0f}%">{escape(text)}</prosody></voice></speak>')


def _piper_job(voice, rate, folder):
    model, _, person = voice.partition("#")
    program = find_piper(folder)
    if not program:
        raise VoiceError(PIPER_TIP)
    if not Path(model).is_file():
        raise VoiceError(f"La voz «{Path(model).stem}» de Piper ya no está en su carpeta.")
    return [program, "--model", model, "--json-input", "--length_scale", f"{1 / rate:.3f}", *(["--speaker", person] if person else [])]


class _Reader:
    """Un motor abierto con una voz y una velocidad: read(texto, archivo). Lee muchos fragmentos sin volver a cargar la voz."""

    def __init__(self, voice, rate, pitch, lang, folder):
        self.engine, _, self.voice = voice.partition(":")
        self.rate, self.pitch, self.lang = rate, pitch, lang
        if self.engine not in ENGINES or not self.voice:
            raise VoiceError("Elige una voz para el narrador.")
        command = _powershell(READ) if self.engine == "windows" else _piper_job(self.voice, rate, folder)
        # Piper lee mal las rutas con tildes que le llegan por la entrada: trabaja en su carpeta, con un nombre sin ellas
        self.temp = tempfile.TemporaryDirectory(prefix="lnepub-voz-", ignore_cleanup_errors=True)
        self.said = tempfile.TemporaryFile()  # lo que cuente por stderr: una tubería sin leer lo dejaría parado
        try:
            self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.said,
                                         cwd=self.temp.name, creationflags=NO_WINDOW)
        except OSError as e:
            self.said.close()
            self.temp.cleanup()
            raise VoiceError(f"No se pudo abrir {ENGINES[self.engine]}: {disk_reason(e)}.") from e

    def read(self, text, out):
        made = Path(self.temp.name) / "voz.wav"
        made.unlink(missing_ok=True)
        job = {"voice": self.voice, "ssml": _ssml(self.voice, self.lang, text, self.rate, self.pitch), "out": str(made)} \
            if self.engine == "windows" else {"text": text, "output_file": made.name}
        # ASCII: ninguna codificación de consola por medio
        try:
            self.proc.stdin.write(json.dumps(job).encode("ascii") + b"\n")
            self.proc.stdin.flush()
            watch = threading.Timer(PATIENCE, self.proc.kill)
            watch.start()
            try:
                answer = self.proc.stdout.readline().decode("utf-8", errors="replace").strip()
            finally:
                watch.cancel()
        except OSError:
            answer = ""
        try:
            with wave.open(str(made), "rb") as w:
                good = w.getnframes() > 0 and w.getsampwidth() == 2
        except (OSError, EOFError, wave.Error):
            good = False
        if not answer or answer.startswith("no ") or not good:
            self.said.seek(0)
            detail = answer[3:] or self.said.read()[-400:].decode("utf-8", errors="replace").strip() or "se cerró sin decir por qué"
            raise VoiceError(f"{ENGINES[self.engine]} no pudo leer «{text[:60]}»: {detail[:300]}")
        shutil.move(made, out)

    def close(self):
        with contextlib.suppress(OSError):
            self.proc.stdin.close()
        self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()
        self.said.close()
        self.temp.cleanup()


@contextlib.contextmanager
def synthesise(lang="es", folder=""):
    """Un read(texto, archivo, voz, velocidad, tono) que deja abierto el motor de cada voz hasta el final. A Piper el tono no le llega."""
    readers = {}

    def read(text, out, voice, rate=1.0, pitch=0):
        key = (voice, rate, pitch)
        if key not in readers:
            if len(readers) >= 6:  # cada voz de Piper ocupa memoria: se cierra la más antigua
                readers.pop(next(iter(readers))).close()
            readers[key] = _Reader(voice, rate, pitch, lang, folder)
        try:
            readers[key].read(text, out)
        except VoiceError:
            readers.pop(key).close()
            raise
    try:
        yield read
    finally:
        for reader in readers.values():
            reader.close()


def preview(text, out, voice, rate=1.0, pitch=0, lang="es", folder=""):
    """Un texto corto en un WAV, para escuchar cómo suena."""
    with synthesise(lang, folder) as read:
        read(text, out, voice, rate, pitch)
    return out
