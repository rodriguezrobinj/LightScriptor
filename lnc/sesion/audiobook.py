"""El audiolibro de un libro abierto: lo elegido (reparto, pronunciación), que vive junto al libro; lo grabado, que vive con las
preferencias; y la grabación, capítulo a capítulo en otro proceso, que se puede cortar y seguir otro día."""
import hashlib
import json
import logging
import shutil
import tempfile
import threading
from pathlib import Path

from lnc.motor import audio, convert
from lnc.motor.export.ir import build_document
from lnc.sesion.conversion import _write_book_epub
from lnc.util import sidefiles

from . import work

LOG = logging.getLogger("audio")
TAIL = ".lnepub.audio.json"
KINDS = {"m4b": "M4B con capítulos", "mp3": "MP3, uno por capítulo", "epub": "EPUB 3 con audio sincronizado", "wav": "WAV, uno por capítulo"}


def clean(data):
    """{"cast", "spelling", "slow", "skip"} con solo lo que se entiende."""
    data = data if isinstance(data, dict) else {}
    rows = data.get("spelling")
    slow, skip = data.get("slow"), data.get("skip")
    return {"cast": audio.clean_cast(data.get("cast")),
            "spelling": [[str(a), str(b)] for a, b in (r for r in rows if isinstance(r, list) and len(r) == 2)] if isinstance(rows, list) else [],
            "skip": [t for t in skip if isinstance(t, str)] if isinstance(skip, list) else [],  # títulos de los capítulos que no van
            "slow": min(3.0, max(.3, slow)) if type(slow) in (int, float) else 1.0}


def load(book):
    try:
        return clean(json.loads(sidefiles.path(book, TAIL).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return clean({})


def save(book, data):
    sidefiles.write_json(sidefiles.path(book, TAIL), clean(data))


def folder(book):
    """Donde se guarda lo grabado de un libro: pesa demasiado para ir a su lado."""
    return sidefiles.SETTINGS.parent / "audio" / hashlib.sha1(str(Path(book).resolve()).lower().encode()).hexdigest()[:16]


def script(book, chapters, removed, options, speakers, data):
    """([Chapter], {número de párrafo: texto}, portada o None) del libro como saldría ahora: con sus reemplazos, sin lo que se quita."""
    doc = build_document(book, chapters, removed, options.get("breaks", ()), options.get("replacements", ()), options.get("typography", False))
    voices = {who for who, given in data["cast"].items() if who}
    found = audio.reading(doc)
    return ([audio.Chapter(title, audio.fragments(rows, speakers, voices, data["spelling"], data["slow"])) for title, rows in found],
            {number: text for _, rows in found for number, _, text, _ in rows}, (doc.cover.data, doc.cover.ext) if doc.cover else None)


def record(where, chapter, cast, lang, piper):
    """Un capítulo, en el proceso de trabajo. Cada fragmento queda en su archivo, así que cortarlo no pierde los que ya están."""
    with audio.synthesise(lang, piper) as read:
        return audio.record(where, chapter, cast, read)


class Recording:
    """La grabación en marcha: un hilo que pasa cada capítulo a otro proceso. Se mira con at, error y running."""

    def __init__(self, where, chapters, cast, lang, piper, apart=work.apart):
        self.where, self.chapters, self.cast, self.error, self.at = where, list(chapters), cast, "", None
        self.stop, self.apart, self.args = threading.Event(), apart, (cast, lang, piper)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    @property
    def running(self):
        return self.thread.is_alive()

    def cancel(self):
        self.stop.set()

    def _run(self):
        try:
            for chapter in self.chapters:
                self.at = chapter
                if self.stop.is_set():
                    return
                if audio.ready(self.where, chapter, self.cast) < len(chapter.fragments):
                    self.apart(record, self.where, chapter, *self.args, stop=self.stop)
        except convert.BookError as e:
            self.error = str(e)
        except Exception as e:
            LOG.exception("La grabación falló")
            self.error = f"Fallo inesperado al grabar: {e or type(e).__name__}"
        finally:
            self.at = None


def deliver(kind, out, where, chapters, cast, meta, picture, parts, progress=None):
    """Monta lo ya grabado en el formato kind y lo comprueba. out: el archivo, o la carpeta con mp3 y wav. parts: (libro, capítulos, quitados,
    opciones) para «epub». Devuelve ([archivo], [aviso])."""
    if any(audio.ready(where, c, cast) < len(c.fragments) for c in chapters):
        raise convert.BookError("Faltan capítulos por grabar.")
    tell = progress or (lambda done, total: None)
    with tempfile.TemporaryDirectory(prefix="lnepub-audio-", ignore_cleanup_errors=True) as temp:
        temp = Path(temp)
        made, total = [], len(chapters) * 2
        for n, chapter in enumerate(chapters, 1):
            wav = temp / f"{n:03}.wav"
            made.append((chapter.title, wav, audio.join(where, chapter, cast, wav)))
            tell(n, total)
        cover = temp / f"portada.{picture[1]}" if picture and picture[1] in ("jpg", "png") else None
        if cover:
            cover.write_bytes(picture[0])
        if kind == "wav":
            files = audio.write_wav(made, out)
        elif kind == "mp3":
            files = audio.write_mp3(made, out, meta, cover, lambda n, _: tell(len(chapters) + n, total))
        elif kind == "m4b":
            files = audio.write_m4b(made, out, meta, cover)
        else:
            book, starts, removed, options, texts = parts
            plain = temp / "libro.epub"
            notes = _write_book_epub(book, starts, plain, removed, options | {"epub2": False, "kepub": False}, None)[0]
            notes += audio.write_epub(plain, out, made, texts, meta)
            return [Path(out)], notes + convert.check_epub(out)
        tell(total, total)
        return files, audio.verify(files, made, meta, cover)


def forget(book):
    """Borra todo lo grabado de un libro."""
    shutil.rmtree(folder(book), ignore_errors=True)


def size(book):
    where = folder(book)
    return sum(p.stat().st_size for p in where.glob("*.wav")) if where.is_dir() else 0
