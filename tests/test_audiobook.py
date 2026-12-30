"""Audiolibro con una voz de juguete que da un tono por letra: guion, caché, reanudación, montaje, EPUB sincronizado y la ventana. Con ffmpeg
en el equipo se comprueban de verdad MP3 y M4B; sin él, que se diga cómo instalarlo y lo grabado siga."""
import math
import re
import shutil
import wave
import zipfile
from array import array
from pathlib import Path
from unittest.mock import patch

from lnc.motor import audio, convert
from lnc.motor.convert import BookError
from lnc.motor.export.ir import build_document
from lnc.qt.qtk import messagebox
from lnc.sesion import audiobook
from lnc.ventana import audiobook as window
from tests.helpers import visible_window, wait_for

TMP = None
VOICE, OTHER = "windows:Una", "windows:Otra"
TEXT = """---
title: El faro
author: Autora de prueba
lang: es
---

# Capítulo 1: La escalera

El faro se encendía cada noche. Nadie sabía quién subía.

—¿Quién anda ahí? —preguntó Lía, con la mano en la *barandilla*—. ¡Contesta!

—Soy yo —dijo Rem.

***

Lunaria calló.

# Capítulo 2: Marea = baja; #1

- aceite
- barcas

Volvió con la luz del alba.
"""


class Toy:
    """read de voices.synthesise: apunta lo que se le pide y deja 10 ms de tono por letra. fail_at: en la petición que se corta."""

    def __init__(self, rate=22050, fail_at=0):
        self.asked, self.rate, self.fail_at = [], rate, fail_at

    def __call__(self, text, out, voice, rate=1.0, pitch=0):
        self.asked.append((text, voice, rate, pitch))
        if len(self.asked) == self.fail_at:
            Path(out).write_bytes(b"a medias")
            raise audio.VoiceError("se cortó")
        frames = int(self.rate * .01 * len(text) / rate)
        with wave.open(str(out), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.rate)
            w.writeframes(array("h", (int(8000 * math.sin(n / 9)) for n in range(frames))).tobytes())


def novel(name, text=TEXT):
    folder = TMP / f"audio-{name}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    path = folder / "faro.md"
    path.write_text(text, encoding="utf-8")
    return path


def script(path, cast, spelling=(), speakers=None):
    book = convert.analyze(str(path))
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    speakers = speakers if speakers is not None else {2: "Lía", 3: "Rem"}
    data = audiobook.clean({"cast": cast, "spelling": [list(p) for p in spelling]})
    return (book, chapters), *audiobook.script(book, chapters, [], {}, speakers, data), data["cast"]


def test_only_what_changed_is_recorded_again():
    cast = {"": {"voice": VOICE}, "Lía": {"voice": OTHER, "rate": 1.2}, "Rem": {"voice": OTHER, "pitch": -4}}
    path = novel("guion")
    where, toy = path.parent / "grabado", Toy()
    _, chapters, _, _, clean = script(path, cast, [("Lunaria", "Lunária")])
    assert [c.title for c in chapters] == ["Capítulo 1: La escalera", "Capítulo 2: Marea = baja; #1"]
    assert [(f.who, f.text) for f in chapters[0].fragments][2:6] == [
        ("Lía", "¿Quién anda ahí?"), ("", "preguntó Lía, con la mano en la barandilla"), ("Lía", "¡Contesta!"), ("Rem", "Soy yo")]
    assert chapters[0].fragments[-1].text == "Lunária calló." and chapters[0].fragments[-2].pause == audio.PAUSES["break"]
    total = sum(len(c.fragments) for c in chapters)

    broken = Toy(fail_at=4)
    try:
        audio.make(where, chapters, clean, broken, path.parent)
        raise AssertionError("no se cortó")
    except BookError:
        pass
    assert len(list(where.iterdir())) == 3, "lo grabado antes del corte se queda, y nada a medias"
    audio.make(where, chapters, clean, toy, path.parent)
    assert len(toy.asked) == total - 3 and ("Soy yo", OTHER, 1.0, -4) in toy.asked

    path.write_text(TEXT.replace("Volvió con la luz", "Volvió sin la luz"), encoding="utf-8")
    _, chapters, _, _, clean = script(path, cast | {"Rem": {"voice": VOICE}}, [("Lunaria", "Lunária")])
    toy.asked.clear()
    audio.make(where, chapters, clean, toy, path.parent)
    assert sorted(a[0] for a in toy.asked) == ["Soy yo", "Volvió sin la luz del alba."]
    assert audio.prune(where, chapters, clean) == 2 and audio.ready(where, chapters[0], clean) == len(chapters[0].fragments)


def test_audio_files_keep_order_time_and_data():
    path = novel("archivos")
    (book, starts), chapters, texts, picture, cast = script(path, {"": {"voice": VOICE}, "Lía": {"voice": OTHER}})
    where = path.parent / "grabado"
    for chapter in chapters:  # una voz a otra velocidad de muestreo: se iguala al montar
        audio.record(where, chapter, cast, Toy(16000 if chapter is chapters[1] else 22050))
    meta = {"title": "El faro", "author": "Autora de prueba", "narrator": "Una", "lang": "es"}
    out = path.parent / "salida"
    files, wrong = audiobook.deliver("wav", out, where, chapters, cast, meta, picture, None)
    assert not wrong and [p.name for p in files] == ["01 - Capítulo 1 La escalera.wav", "02 - Capítulo 2 Marea = baja; #1.wav"]
    want = sum(int(22050 * .01 * len(f.text)) / 22050 + f.pause for f in chapters[1].fragments)
    assert abs(audio.chapters.seconds(files[1]) - want) < .01
    with patch.object(audio.files, "ffmpeg", return_value=None):
        try:
            audiobook.deliver("m4b", path.parent / "x.m4b", where, chapters, cast, meta, picture, None)
            raise AssertionError("sin ffmpeg no puede")
        except BookError as e:
            assert "winget install" in str(e)
    assert audio.ready(where, chapters[0], cast) == len(chapters[0].fragments) and not (path.parent / "x.m4b").exists()
    if not audio.ffmpeg() or not audio.ffmpeg("ffprobe"):
        print("  (sin ffmpeg: no se comprueban MP3, M4B ni EPUB)")
        return
    for kind, target in (("m4b", path.parent / "faro.m4b"), ("mp3", path.parent / "mp3")):
        files, wrong = audiobook.deliver(kind, target, where, chapters, cast, meta, picture, None)
        assert not wrong and all(p.is_file() for p in files), wrong
    assert audio.verify([path.parent / "faro.m4b"], [("a", w, t) for _, w, t in _made(where, chapters[:1], cast, path.parent)], meta), \
        "verify no ve que faltan capítulos"

    epub = path.parent / "faro (audio).epub"
    files, wrong = audiobook.deliver("epub", epub, where, chapters, cast, meta, picture, (book, starts, [], {}, texts))
    assert not wrong, wrong
    with zipfile.ZipFile(epub) as z:
        package = z.read("OEBPS/content.opf").decode("utf-8")
        for n, chapter in enumerate(chapters, 1):
            smil = z.read(f"OEBPS/smil/{n:03}.smil").decode("utf-8")
            clips = [(float(a) * 60 + float(b), float(c) * 60 + float(d)) for a, b, c, d in re.findall(
                r'clipBegin="0:(\d+):([\d.]+)" clipEnd="0:(\d+):([\d.]+)"', smil)]
            blocks = list(dict.fromkeys(f.block for f in chapter.fragments))
            assert len(clips) == len(blocks) and clips[0][0] == 0 and all(a[1] == b[0] and a[0] < a[1] for a, b in zip(clips, clips[1:]))
            page = z.read(f"OEBPS/{re.search(r'src="../([^#]+)#', smil)[1]}").decode("utf-8")
            for mark, block in zip(re.findall(r'<text src="[^#]+#([^"]+)"', smil), blocks):
                said = re.search(rf'<(\w+)[^>]* id="{mark}"[^>]*>(.*?)</\1>', page, re.S)[2]
                assert audio.overlay._key(re.sub("<[^>]+>", "", said)) == audio.overlay._key(texts[block])
        assert package.count("media-overlay=") == 2 and package.count('property="media:duration"') == 3


def _made(where, chapters, cast, folder):
    return [(c.title, folder / f"t{n}.wav", audio.join(where, c, cast, folder / f"t{n}.wav")) for n, c in enumerate(chapters)]


def test_hidden_removed_and_tables_are_not_read():
    path = novel("fuera", TEXT + "\n| uno | dos |\n|---|---|\n| tres | cuatro |\n")
    book = convert.analyze(str(path))
    starts = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    rows = audio.reading(build_document(book, starts[:1], [starts[1][0]]))
    assert [title for title, _ in rows] == ["Capítulo 1: La escalera"]
    long = audio.fragments([(0, "p", "Una frase corta. " * 120, 0)])
    assert len(long) > 2 and all(len(f.text) <= 700 for f in long) and " ".join(f.text for f in long) == ("Una frase corta. " * 120).strip()


def test_window_records_resumes_and_exports():
    path = novel("ventana")
    toy = Toy()

    def here(work, where, chapter, cast, lang, piper, stop):
        audio.record(where, chapter, cast, toy, stop=stop.is_set)
    voices = [(VOICE, "Una", "es-ES"), (OTHER, "Otra", "es-MX")]
    root, h = visible_window()
    real = audiobook.Recording
    with patch.object(audio, "voices", return_value=voices), patch.object(window.engine, "Recording", lambda *a: real(*a, apart=here)), \
            patch.object(messagebox, "askyesno", return_value=True), patch.object(window, "play") as sound:
        try:
            h.open_path(str(path))
            wait_for(lambda: h.book is not None and not h.done)
            h.tr_notes = "Lía: guardesa\nRem: criada"
            view = window.show(h).view
            assert "Lía" in view.rows, list(view.rows)
            voice = view.rows["Lía"][0]
            voice.setCurrentIndex(voice.findData(OTHER))
            view.table.selection_set("1")
            view.skip()
            view.record()
            wait_for(lambda: not h.recording.running, 20)
            assert {a[1] for a in toy.asked} == {VOICE, OTHER} and not any("alba" in a[0] for a in toy.asked), "grabó lo que se dejó fuera"
            assert view.states()[0] == view.states()[1] and view.save_btn.isEnabled()
            view.skip()
            view.record()
            wait_for(lambda: not h.recording.running, 20)
            assert any("alba" in a[0] for a in toy.asked) and len(toy.asked) == len({a for a in toy.asked}), "volvió a grabar lo que ya estaba"
            view.listen()
            assert sound.call_args.args[0].is_file()
            out = path.parent / "wav"
            with patch.object(window.filedialog, "askdirectory", return_value=str(out)), patch.object(h, "open_external"):
                view.export("wav")
                wait_for(lambda: not h.done)
            assert len(list(out.rglob("*.wav"))) == 2 and "Comprobado" in view.status.text(), view.status.text()
            view.win.close()
            assert window.show(h).view.data["cast"]["Lía"]["voice"] == OTHER, "el reparto no se guardó"
            view = h.audio_window.view
            view.forget()
            assert view.states()[0] == 0
        finally:
            root.destroy()
