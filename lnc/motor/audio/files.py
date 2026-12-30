"""Del WAV de cada capítulo a los archivos que se escuchan: MP3 por capítulo o un M4B con capítulos y portada, con el ffmpeg del equipo. Sin
él, los WAV se guardan igual. verify vuelve a leer lo escrito y comprueba duración, orden, capítulos y datos."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .chapters import seconds
from .voices import NO_WINDOW, VoiceError

FFMPEG_TIP = ("Para MP3, M4B y EPUB con audio hace falta ffmpeg, que es libre y se instala aparte: abre «Símbolo del sistema», escribe "
              "winget install Gyan.FFmpeg y vuelve a intentarlo. Lo grabado se conserva, y puedes guardarlo ya en WAV.")
BITRATE = "96k"
SLACK = .3  # segundos de más o de menos que puede dar el códec en cada capítulo


def ffmpeg(name="ffmpeg"):
    """ffmpeg o ffprobe del equipo, o None. También los que WinGet acaba de instalar, que aún no están en el PATH de esta ventana."""
    links = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
    return shutil.which(name) or (str(links) if links.is_file() else None)


def _run(name, *args):
    program = ffmpeg(name)
    if not program:
        raise VoiceError(FFMPEG_TIP)
    done = subprocess.run([program, "-hide_banner", "-loglevel", "error", *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True,
                          creationflags=NO_WINDOW)
    if done.returncode:
        raise VoiceError(f"ffmpeg no pudo escribir el audio: {done.stderr.decode('utf-8', errors='replace').strip()[-300:]}")
    return done.stdout.decode("utf-8", errors="replace")


def _clean(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")[:80] or "Capítulo"


def _names(chapters, ext):
    digits = max(2, len(str(len(chapters))))
    return [f"{n:0{digits}} - {_clean(title)}{ext}" for n, (title, _, _) in enumerate(chapters, 1)]


def _put(temp, folder, names):
    """Lo ya hecho entero, a su carpeta: si algo falla antes, lo que había sigue."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        part = folder / f"{name}.tmp"
        shutil.copyfile(Path(temp) / name, part)
        os.replace(part, folder / name)
    return [folder / name for name in names]


def write_wav(chapters, folder):
    """Un WAV por capítulo, sin ningún programa de fuera."""
    names = _names(chapters, ".wav")
    with tempfile.TemporaryDirectory(prefix="lnepub-wav-") as temp:
        for (_, wav, _), name in zip(chapters, names):
            shutil.copyfile(wav, Path(temp) / name)
        return _put(temp, folder, names)


def _tags(**tags):
    return [part for key, value in tags.items() if value for part in ("-metadata", f"{key}={value}")]


def write_mp3(chapters, folder, meta, cover=None, progress=None):
    """Un MP3 por capítulo, con sus datos y la portada, y la lista .m3u8 en orden."""
    names = _names(chapters, ".mp3")
    with tempfile.TemporaryDirectory(prefix="lnepub-mp3-") as temp:
        for n, ((title, wav, _), name) in enumerate(zip(chapters, names), 1):
            picture = ["-i", cover, "-map", "0:a", "-map", "1:v", "-c:v", "copy", "-metadata:s:v", "comment=Cover (front)"] if cover else []
            _run("ffmpeg", "-y", "-i", wav, *picture, "-c:a", "libmp3lame", "-b:a", BITRATE, "-id3v2_version", "3",
                 *_tags(title=title, album=meta.get("title"), artist=meta.get("author"), album_artist=meta.get("author"),
                        composer=meta.get("narrator"), track=f"{n}/{len(chapters)}", genre="Audiobook", language=meta.get("lang")),
                 Path(temp) / name)
            if progress:
                progress(n, len(chapters))
        book = _clean(meta.get("title") or "Audiolibro") + ".m3u8"
        lines = ["#EXTM3U", *(line for (title, wav, _), name in zip(chapters, names) for line in (f"#EXTINF:{round(seconds(wav))},{title}", name))]
        (Path(temp) / book).write_text("\n".join(lines) + "\n", encoding="utf-8")
        return _put(temp, folder, [*names, book])


def _escaped(value):
    return re.sub(r"([=;#\\\n])", r"\\\1", str(value))


def write_m4b(chapters, out, meta, cover=None):
    """Un solo M4B con capítulos, datos y portada."""
    out = Path(out)
    with tempfile.TemporaryDirectory(prefix="lnepub-m4b-") as temp:
        temp, at = Path(temp), 0
        info = [";FFMETADATA1", *(f"{k}={_escaped(v)}" for k, v in {
            "title": meta.get("title"), "album": meta.get("title"), "artist": meta.get("author"), "album_artist": meta.get("author"),
            "composer": meta.get("narrator"), "comment": meta.get("description"), "genre": "Audiobook"}.items() if v)]
        sounds = []
        for n, (title, wav, _) in enumerate(chapters):
            local = temp / f"{n}.wav"  # un nombre sin comillas ni tildes para la lista de ffmpeg
            try:
                os.link(wav, local)
            except OSError:
                shutil.copyfile(wav, local)
            sounds.append(f"file '{local.name}'")
            end = at + round(seconds(wav) * 1000)
            info += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={at}", f"END={end}", f"title={_escaped(title)}"]
            at = end
        (temp / "lista.txt").write_text("\n".join(sounds), encoding="utf-8")
        (temp / "datos.txt").write_text("\n".join(info) + "\n", encoding="utf-8")
        picture = ["-i", cover, "-map", "0:a", "-map", "2:v", "-c:v", "copy", "-disposition:v", "attached_pic"] if cover else ["-map", "0:a"]
        _run("ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", temp / "lista.txt", "-i", temp / "datos.txt", *picture, "-map_metadata", "1",
             "-map_chapters", "1", "-c:a", "aac", "-b:a", BITRATE, "-movflags", "+faststart", "-f", "mp4", temp / "libro.m4b")
        part = out.with_name(out.name + ".tmp")
        shutil.copyfile(temp / "libro.m4b", part)
        os.replace(part, out)
    return [out]


def _look(path):
    return json.loads(_run("ffprobe", "-show_format", "-show_chapters", "-show_streams", "-of", "json", path))


def verify(paths, chapters, meta, cover=None):
    """[problema] de lo escrito, leído otra vez: que dure lo que se grabó, que los capítulos vayan en su orden y a su hora, y que lleve los
    datos y la portada."""
    out, sounds = [], [Path(p) for p in paths if Path(p).suffix != ".m3u8"]
    lengths = [seconds(wav) for _, wav, _ in chapters]

    def same(name, real, wanted, slack):
        if abs(real - wanted) > slack:
            out.append(f"{name}: dura {real:.1f} s y tenía que durar {wanted:.1f} s.")
    if len(sounds) == 1 and sounds[0].suffix == ".m4b":
        found, at = _look(sounds[0]), 0
        same(sounds[0].name, float(found["format"]["duration"]), sum(lengths), SLACK + .001 * sum(lengths))
        listed = found.get("chapters", [])
        if [c.get("tags", {}).get("title") for c in listed] != [title for title, _, _ in chapters]:
            out.append("Los capítulos del M4B no son los del libro, o no van en su orden.")
        else:
            for (title, _, _), chapter, length in zip(chapters, listed, lengths):
                same(f"Inicio de «{title}»", float(chapter["start_time"]), at, SLACK)
                at += length
        checks = [(sounds[0], found, {"title": meta.get("title"), "artist": meta.get("author")})]
    else:
        checks = []
        if len(sounds) != len(chapters):
            out.append(f"Hay {len(sounds)} archivos para {len(chapters)} capítulos.")
        for n, (path, (title, _, _), length) in enumerate(zip(sounds, chapters, lengths), 1):
            if path.suffix == ".wav":
                same(path.name, seconds(path), length, .01)
                continue
            found = _look(path)
            same(path.name, float(found["format"]["duration"]), length, SLACK)
            checks.append((path, found, {"title": title, "album": meta.get("title"), "artist": meta.get("author"), "track": f"{n}/{len(chapters)}"}))
    for path, found, wanted in checks:
        tags = {k.lower(): v for k, v in found["format"].get("tags", {}).items()}
        out += [f"{path.name}: falta o no coincide «{key}»." for key, value in wanted.items() if value and tags.get(key) != value]
        if cover and not any(s.get("codec_type") == "video" for s in found.get("streams", [])):
            out.append(f"{path.name}: no lleva la portada.")
    return out
