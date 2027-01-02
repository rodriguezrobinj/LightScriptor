"""La traducción guardada: caídas entre dos pasos, copias junto al libro, dos ventanas y archivos de otras versiones. Sin
ventana y con un proveedor falso."""
import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from lnc.motor import translate
from lnc.sesion import translation
from lnc.sesion.translation import exchange, jobs, service, store
from lnc.util import sidefiles

from tests.translation_tools import FakeTransport, broken_disk, http_error, offline, spanish

TMP = None
AI = "DeepSeek"
BOOK = [("One", ["Chapter One", "The clock struck twelve and nobody in the whole tower moved a finger that night.", "“Yes.”",
                 "She left the silver key on the table before the bells began to ring again."]),
        ("Two", ["Chapter Two", "“Yes.”", "He looked for the key in every drawer of the house until the morning came."])]


@contextlib.contextmanager
def place(name):
    """Una carpeta con su libro y sus propios datos de la aplicación: (ruta del pdf)."""
    folder = TMP / f"guardado-{name}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    with patch.object(sidefiles, "SETTINGS", folder / "datos" / "ajustes.json"):
        try:
            yield folder / "Libro.pdf"
        finally:
            service.close_all()


def opened(pdf, book=BOOK, **options):
    found = translation.open_book(pdf, **options)
    found.place(book)
    return found


def crash():
    """La aplicación muere: nada se exporta ni se cierra con orden."""
    for found in list(service._OPEN.values()):
        with patch.object(found, "export", lambda: True):
            found.drop()


def order(**changes):
    return translate.Order(**{"engine": AI, "src": "en", "dst": "es", "style": {"honorifics": True}, "workers": 1} | changes)


def translated(found, fake=None, ids=None, wanted=None, **options):
    """El Job de traducir esos párrafos (o todos), terminado."""
    ids = ids or [p.id for p in found.places]
    with offline(fake or FakeTransport(say=spanish)):
        job = translation.Job(found, wanted or order(), ids, "clave-falsa", **options).start()
        job.wait(20)
    assert not job.active, "el trabajo no terminó"
    return job


def hand(text, **more):
    return {"text": text, "hand": True, "src": "en", "dst": "es"} | more


def texts(pdf):
    return {k: v["text"] for k, v in translation.read(pdf)["done"].items()}


def die_at(pdf, point, settings):
    """En otro proceso: traduce el libro y muere sin despedirse en ese punto."""
    sidefiles.SETTINGS = Path(settings)
    die = lambda *args, **kwargs: os._exit(7)  # noqa: E731
    then_die = lambda work: lambda *args, **kwargs: (work(*args, **kwargs), die())  # noqa: E731
    fake = FakeTransport(script=die if point == "enviada" else None, say=spanish)
    if point == "repaso":  # la IA deja frases sin traducir y se muere cuando se le pide repasarlas
        fake = FakeTransport(script=lambda n, asked, body: die() if n else None, say=lambda text: text)
    if point == "transaccion":  # todo escrito y sin confirmar
        store.Store._entries = then_die(store.Store._entries)
    if point == "confirmada":
        service.Translation.deliver = then_die(service.Translation.deliver)
    translated(opened(Path(pdf)), fake)


def test_every_crash_point_keeps_what_was_paid():
    """La aplicación muere con la petición recién enviada, mientras se repasa lo recibido, a mitad de la transacción y tras
    confirmar: al volver no falta nada confirmado, lo recibido se aprovecha sin red y solo lo que salió sin respuesta queda
    en duda. Nunca llegó a escribir junto al libro."""
    with place("caidas") as pdf:
        code = "import sys; from tests import test_translation_store as t; t.die_at(*sys.argv[1:])"
        points = ("enviada", "repaso", "transaccion", "confirmada")
        books = {point: pdf.parent / point / "Libro.pdf" for point in points}
        for book in books.values():
            book.parent.mkdir()
        dying = [subprocess.Popen([sys.executable, "-c", code, str(books[point]), point, str(sidefiles.SETTINGS)],
                                  cwd=Path(__file__).parent.parent) for point in points]
        assert [process.wait(60) for process in dying] == [7] * 4, "alguno no murió donde debía"
        for point, book in books.items():
            assert not translation.path(book).exists()
            with offline():  # recuperar no usa la red
                found = opened(book)
            first = {p.id for p in found.places if p.text in BOOK[0][1]}  # el primer lote y la frase que se repite
            got = set() if point == "enviada" else first
            assert (set(found.entries), found.store.unknown()) == (got, first - got), point
            assert found.unexported == set(found.entries), "la copia junto al libro queda pendiente"
            last, ids = found.unfinished()
            assert last["state"] == "interrumpido" and len(ids) == len(found.places) - len(found.entries), (point, ids)
            fake = FakeTransport(say=spanish)
            with offline(fake):
                jobs.resume(found, last, order(), ids, "k").start().wait(20)
            assert len(found.entries) == len(found.places) and len(fake.calls) == (1 if got else 2), point


def test_a_dead_process_leaves_the_book_usable():
    """Otra aplicación tiene el libro: se dice, no se abren las dos. Si esa muere de golpe, el libro queda libre y con lo que
    confirmó, aunque nunca llegara a escribir junto al libro."""
    with place("proceso") as pdf:
        code = ("import sys, os; from pathlib import Path; from lnc.util import sidefiles; sidefiles.SETTINGS = Path(sys.argv[2]);"
                "from lnc.sesion import translation; b = translation.open_book(Path(sys.argv[1]));"
                "p = b.place([('One', ['Hello there.'])]); b.put({p[0].id: {'text': 'Hola.', 'hand': True, 'src': 'en', 'dst': 'es'}});"
                "print('listo', flush=True); sys.stdin.read(1); os._exit(1)")
        other = subprocess.Popen([sys.executable, "-c", code, str(pdf), str(sidefiles.SETTINGS)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, cwd=Path(__file__).parent.parent, text=True)
        try:
            assert other.stdout.readline().strip() == "listo"
            try:
                translation.open_book(pdf)
                raise AssertionError("se abrió dos veces a la vez")
            except translation.Busy:
                pass
        finally:
            other.communicate("x", timeout=20)
        assert not translation.path(pdf).exists()
        assert [v["text"] for v in opened(pdf, [("One", ["Hello there."])]).entries.values()] == ["Hola."]


def test_two_answers_and_a_late_one():
    """Dos sitios con la misma frase llevan cada uno su traducción, sobreviven a cerrar y abrir, y lo que llega tarde para un
    párrafo ya corregido o borrado queda de alternativa."""
    with place("variantes") as pdf:
        found = opened(pdf)
        first, second = [p.id for p in found.places if p.text == "“Yes.”"]
        found.put({first: hand("—Sí."), second: hand("—Así es, señor.")})
        found.close()
        found = opened(pdf)
        assert (found.entries[first]["text"], found.entries[second]["text"]) == ("—Sí.", "—Así es, señor.")
        # el formato de siempre no sabe de variantes: no se aplanan en «done», van aparte
        data = json.loads(translation.path(pdf).read_text("utf-8"))
        assert translate.key("“Yes.”") not in data["done"] and set(data["apariciones"]) == {first, second}
        # otra frase igual aparece en el libro: no se elige una de las dos, se ofrecen
        third = found.place([*BOOK, ("Three", ["“Yes.”"])])[-1].id
        assert third not in found.entries and len(found.alternatives[third]) == 2

        fake = FakeTransport(say=spanish)
        arrived, go = fake.hold("The clock struck")
        clock, key_ = (next(p.id for p in found.places if word in p.text) for word in ("clock", "silver"))
        with offline(fake):
            job = translation.Job(found, order(), [clock, key_, first], "k").start()
            assert arrived.wait(10)
            found.put({clock: hand("Escrito mientras llegaba.")})
            found.put({first: None})
            go.set()
            job.wait(20)
        assert found.entries[clock]["text"] == "Escrito mientras llegaba." and first not in found.entries
        assert found.alternatives[clock][0]["why"] == service.LATE and key_ in found.entries
        found.export()
        found.put({}, late=[(clock, hand("Otra que llegó tarde.") | {"why": service.LATE})])
        crash()
        found = opened(pdf)
        found.export()
        assert "Otra que llegó tarde." in translation.path(pdf).read_text("utf-8"), "la copia que viaja con el libro no la tiene"
        assert found.entries[clock]["text"] == "Escrito mientras llegaba." and first not in found.entries, "resucitó"


def test_disk_failure_stops_and_recovers():
    """Con el disco lleno al llegar la respuesta no se pide nada más, nada se pierde en memoria y al volver el disco se guarda
    justo lo que faltaba. Con el disco roto desde el principio no sale ninguna petición."""
    with place("disco") as pdf:
        found = opened(pdf)
        fake = FakeTransport(say=spanish)
        with broken_disk():
            job = translated(found, fake)
        assert job.state == "fallido" and not fake.calls, (job.state, len(fake.calls))

        broken = broken_disk()
        fake.script = lambda n, asked, body: broken.__enter__()
        job = translated(found, fake)
        broken.__exit__(None, None, None)
        assert job.state == "fallido" and len(fake.calls) == 1 and "guardar" in job.error, (job.state, len(fake.calls), job.error)
        assert found.trouble and found.entries, "lo recibido debía seguir en memoria"
        mine = {k: v["text"] for k, v in found.entries.items()}
        assert found.retry() and not found.trouble
        crash()
        assert {k: v["text"] for k, v in opened(pdf).entries.items()} == mine


def test_a_copy_ahead_of_the_database_is_read_again():
    """La base no se pudo escribir y el archivo de junto al libro sí; la aplicación muere: al abrir, lo que solo está en el
    archivo vuelve."""
    with place("adelantado") as pdf:
        found = opened(pdf)
        k = found.places[1].id
        found.put({k: hand("Antes.")})
        assert found.export()
        with patch.object(store.Store, "write", side_effect=OSError(28, "lleno")):  # el archivo sí se puede escribir
            assert not found.put({k: hand("Lo último.")}) and found.export()
        assert "Lo último." in translation.path(pdf).read_text("utf-8")
        crash()
        assert opened(pdf).entries[k]["text"] == "Lo último."


def test_late_answers_survive_a_crash_and_are_not_paid_again():
    """Lo recibido para un párrafo que se corrigió queda de alternativa también si la aplicación muere antes de repartirlo. Y lo
    que llegó mientras se escribía no se vuelve a pedir al continuar."""
    with place("tardias") as pdf:
        found = opened(pdf)
        ids = [p.id for p in found.places if p.text in BOOK[0][1]]

        def stay(self, lot, texts, problems):  # se apunta lo recibido y no pasa de ahí
            raise translate.failure("muerta", "disco")

        with patch.object(jobs._Saver, "saved", stay):
            job = translation.Job(found, order(), ids, "k")
            found.put({ids[1]: hand("Mía.")})
            with offline(FakeTransport(say=spanish)), patch.object(store.Store, "end_job"):
                job.start().wait(20)
        assert not set(found.entries) - {ids[1]}
        crash()
        found = opened(pdf)
        assert found.entries[ids[1]]["text"] == "Mía." and [v["why"] for v in found.alternatives[ids[1]]] == [service.LATE]
        assert set(ids) <= set(found.entries)

        other = next(p.id for p in found.places if "drawer" in p.text)
        view = service.View(found)
        view.held = other  # se está escribiendo en una ventana
        fake = FakeTransport(say=spanish)
        job = translated(found, fake, limits={"requests": 1}, ids=[other])
        assert other not in found.entries and found.alternatives[other][0]["why"] == service.LATE
        with found.store._writing() as db:
            db.execute("UPDATE job SET state = 'pausado' WHERE id = ?", (job.id,))
        assert found.unfinished() is None, "pediría otra vez lo que ya llegó"


def test_a_sentence_that_comes_back_is_not_taken_for_granted():
    """Se borra una de dos frases iguales con traducciones distintas y luego aparece otra igual: recupera la que tenía, con la
    de la otra en «Otras versiones» para mirarla."""
    with place("vuelve") as pdf:
        found = opened(pdf)
        first, second = [p.id for p in found.places if p.text == "“Yes.”"]
        found.put({first: hand("—Sí."), second: hand("—Así es, señor.")})
        found.place([BOOK[0], ("Two", [t for t in BOOK[1][1] if t != "“Yes.”"])])
        back = [p.id for p in found.place(BOOK) if p.text == "“Yes.”"]
        assert back == [first, second] and [v["text"] for v in found.alternatives[second]] == ["—Sí."], found.alternatives


def test_old_file_is_imported_once_and_never_flattened():
    """El .json de siempre se importa con idiomas, manos, memoria y revisión; repetir no duplica; cada repetición hereda la
    traducción que había. Una versión anterior que lo reescribe después no borra las variantes de aquí, y su cambio vale."""
    with place("antiguo") as pdf:
        code = translate.key
        old = {"src": "en", "dst": "es", "done": {
            code("“Yes.”"): {"text": "—Sí.", "hand": True, "src": "en", "dst": "es", "source": "“Yes.”"},
            code("Chapter One"): {"text": "Capítulo Uno", "hand": False, "src": "auto", "dst": "ja", "memory": True},
            code("Gone from the book."): {"text": "Ya no está.", "hand": False, "source": "Gone from the book."},
            code("Chapter Two"): {"text": "Capítulo Dos", "review": {"for": code("Capítulo Dos"), "problem": "Falta algo."}}}}
        translation.path(pdf).write_text(json.dumps(old), "utf-8")
        found = opened(pdf)
        first, second = [p.id for p in found.places if p.text == "“Yes.”"]
        assert found.entries[first]["text"] == found.entries[second]["text"] == "—Sí." and found.entries[second]["hand"]
        chapter = found.entries[code("Chapter One")]
        assert chapter["dst"] == "ja" and chapter["memory"] and found.entries[code("Chapter Two")]["review"]["problem"]
        count = len(found.entries)
        found.close()
        found = opened(pdf)
        assert len(found.entries) == count == 5 and not found.alternatives, (len(found.entries), found.alternatives)
        saved = json.loads(translation.path(pdf).read_text("utf-8")) if found.export() else {}
        assert saved.get("done", old["done"]).keys() == old["done"].keys(), "lo inequívoco va por su clave, como siempre"

        found.put({second: hand("—Por supuesto.")})
        found.close()
        data = json.loads(translation.path(pdf).read_text("utf-8"))
        done = data["done"] | {code("Chapter One"): hand("Capítulo primero")}
        translation.path(pdf).write_text(json.dumps({"src": "en", "dst": "es", "done": done}), "utf-8")  # sin «apariciones»
        found = opened(pdf)
        assert found.entries[second]["text"] == "—Por supuesto." and found.entries[first]["text"] == "—Sí.", found.entries
        assert found.entries[code("Chapter One")]["text"] == "Capítulo primero"


def test_outside_changes_are_merged_not_overwritten():
    """El archivo cambia mientras está abierto: lo de fuera entra, lo escrito a mano gana a lo de la IA y, entre dos escritos a
    mano, queda el de aquí con el otro de alternativa."""
    with place("fuera") as pdf:
        found = opened(pdf)
        a, b, c = [p.id for p in found.places][:3]
        found.put({a: hand("Uno", hand=False), b: hand("Dos"), c: hand("Tres", hand=False)})
        found.export()
        data = json.loads(translation.path(pdf).read_text("utf-8"))
        for k, text in ((a, "Uno de fuera"), (b, "Dos de fuera")):
            data["done"][k]["text"], data["done"][k]["hand"] = text, True
        translation.path(pdf).write_text(json.dumps(data), "utf-8")
        found.put({b: hand("Dos de aquí"), c: hand("Tres de aquí")})
        assert found.export()
        got = texts(pdf)
        assert (got[a], got[b]) == ("Uno de fuera", "Dos de aquí"), got
        assert [v["text"] for v in found.alternatives[b]][:1] == ["Dos de fuera"], found.alternatives
        assert found.entries[c]["text"] == "Tres de aquí"


def test_copies_moves_damage_and_newer_versions():
    """Una copia del libro es otro libro; uno movido, el mismo. Con el .json o la base rotos se rehace uno del otro. Lo que hizo
    una versión más nueva no se toca. Un .json borrado se puede recuperar."""
    with place("copias") as pdf:
        found = opened(pdf)
        a = found.places[0].id
        found.put({a: hand("Original")})
        found.close()
        side, book_id = translation.path(pdf), found.id
        pdf.write_bytes(b"")

        copy = pdf.parent / "copia" / "Libro.pdf"
        copy.parent.mkdir()
        shutil.copy(side, translation.path(copy))
        kept = opened(pdf)  # los dos abiertos a la vez
        other = opened(copy)
        assert other.id != book_id and other.entries[a]["text"] == "Original"
        other.put({a: hand("De la copia")})
        assert kept.entries[a]["text"] == "Original"
        other.close(), kept.close()

        moved = pdf.parent / "movido" / "Libro.pdf"
        moved.parent.mkdir()
        shutil.move(side, translation.path(moved))
        found = opened(moved)
        assert found.id == book_id and found.entries[a]["text"] == "Original", "uno movido perdió su historia"
        found.close()

        side = translation.path(moved)
        side.write_text("{roto", "utf-8")
        found = opened(moved)
        assert found.backup and found.entries[a]["text"] == "Original", "la base debía reponer el .json roto"
        found.put({a: hand("Otra vez")})
        found.close()

        base = store.path_of(book_id)
        base.write_bytes(b"esto no es una base" * 500)
        found = opened(moved)
        assert found.entries[a]["text"] == "Otra vez" and any("dañada" in n for n in found.notices), found.notices
        assert list(base.parent.glob("*.bak")), "la base rota debía apartarse, no borrarse"
        found.close()

        side.unlink()
        found = opened(moved)
        lost = found.older()
        assert not found.entries and [b["id"] for b in lost] == [book_id], "no se ofrece lo de antes"
        assert found.bring_back(book_id) == 1 and found.entries[a]["text"] == "Otra vez"
        found.close()

        whole = json.loads(side.read_text("utf-8"))
        side.write_text(json.dumps(whole | {"version": 99}), "utf-8")
        before = side.read_bytes()
        try:
            opened(moved)
            raise AssertionError("abrió un archivo de una versión más nueva")
        except translation.NewerFile:
            pass
        assert side.read_bytes() == before
        side.write_text(json.dumps(whole), "utf-8")
        with contextlib.closing(sqlite3.connect(store.path_of(whole["libro"]))) as db:
            db.execute("PRAGMA user_version=99")
        try:
            opened(moved)
            raise AssertionError("abrió una base de una versión más nueva")
        except translation.Newer:
            pass


def test_resume_continues_with_the_same_budget():
    """Un trabajo que se para por su tope sigue donde estaba: no repite lo guardado, y el tope cuenta lo ya gastado."""
    with place("reanudar") as pdf:
        found = opened(pdf)
        fake = FakeTransport(say=spanish)
        job = translated(found, fake, limits={"requests": 1})
        assert job.state == "fallido" and "presupuesto" in job.error and len(fake.calls) == 1, (job.state, job.error)
        kept = dict(found.entries)
        crash()
        found = opened(pdf)
        last, ids = found.unfinished()
        assert last["spent"]["requests"] == 1 and not set(ids) & set(kept), (last["spent"], ids)
        assert "clave-falsa" not in json.dumps(found.store.jobs()), "la clave no se guarda"
        with offline(fake):
            again = jobs.resume(found, last, translate.Order.load(last["request"]), ids, "k")
            again.start().wait(20)
            assert again.state == "fallido" and len(fake.calls) == 1, "el tope se reinició al reanudar"
            last, ids = found.unfinished()
            jobs.resume(found, last, translate.Order.load(last["request"]), ids, "k", {"requests": 5}).start().wait(20)
        assert len(found.entries) == len(found.places) and found.unfinished() is None
        assert all(found.entries[k] == v for k, v in kept.items()) and len(fake.calls) == 2


def test_classic_mode_works_without_a_database():
    """El modo anterior guarda solo en el .json; volver al nuevo no pierde nada de lo hecho en él ni las variantes."""
    with place("anterior") as pdf:
        found = opened(pdf)
        first, second = [p.id for p in found.places if p.text == "“Yes.”"]
        found.put({first: hand("—Sí."), second: hand("—Claro.")})
        crash()  # solo está en la base
        found = opened(pdf, classic=True)
        assert found.direct and found.entries[second]["text"] == "—Claro."
        job = translated(found, ids=[p.id for p in found.places if p.id not in (first, second)])
        assert job.state == "terminado" and len(texts(pdf)) == len(found.places), job.error
        found.put({second: hand("—Desde luego.")})
        crash()
        found = opened(pdf)
        assert not found.direct and found.entries[second]["text"] == "—Desde luego." and found.entries[first]["text"] == "—Sí."


def test_nothing_secret_is_written():
    """La clave no llega a la base, al .json, a los sucesos ni a los errores, tampoco si el servidor la repite."""
    secret = "sk-FICTICIA-0123456789"
    with place("secreto") as pdf:
        for code, word in ((401, "clave no es válida"), (400, "error 400")):
            found = opened(pdf)
            translate.forget_limiters()  # sin la espera del fallo anterior

            def script(n, asked, body, code=code):
                raise http_error(code, detail=f"Incorrect API key provided: {secret}")

            with offline(FakeTransport(script)):
                job = translation.Job(found, order(), [p.id for p in found.places], secret).start()
                job.wait(20)
            said = " ".join(map(repr, job.events.queue)) + job.error
            found.close()
            files = b"".join(p.read_bytes() for p in pdf.parent.rglob("*") if p.is_file())
            assert word in job.error, job.error
            assert secret not in said and secret.encode() not in files, "la clave se escapó"
        assert exchange.VERSION == 2


def test_resume_reuses_only_matching_narrative_memory():
    """El segundo resumen depende del primero incluso al retomar solo el segundo capítulo."""
    with place("memoria") as pdf:
        lines = ["The harbour was quiet that morning. " * 12 + str(i) for i in range(30)]
        book = opened(pdf, [("One", lines), ("Two", ["Later " + line for line in lines])])
        wanted = order(profile="equilibrado", workers=2)
        ids = [group[0] for _, group in book.layout]
        fake = FakeTransport(lambda n, texts, body: None if texts else {"summary": f"Chapter memory {n}"}, say=spanish)
        job = translated(book, fake, ids=ids, wanted=wanted)
        assert job.state == "terminado", job.error
        plan = jobs.plan_for(book, wanted, ids[1:])
        assert plan.summaries == 0 and plan.contexts["1"].startswith("Chapter memory")
        book.text[ids[0]] = "A different beginning."
        assert jobs.plan_for(book, wanted, ids[1:]).summaries == 1


def test_policy_block_stops_after_partial_reply_summary_review_or_http():
    """La primera negativa corta el trabajo, incluidos los resúmenes, sin borrar una respuesta parcial."""
    from tests.translation_tools import reply

    def blocked(*args):
        raise http_error(403, detail='{"error":{"code":"content_policy_violation"}}')

    with place("rechazo") as pdf:
        book = opened(pdf)
        fake = FakeTransport(lambda *args: reply({"1": "Capítulo uno"}, finish="content_filter"))
        job = translated(book, fake)
        assert job.state == "bloqueado" and job.fatal and len(fake.calls) == 1, job.error
        assert book.entries[book.places[0].id]["text"] == "Capítulo uno" and book.unfinished() is None
        fake = FakeTransport(blocked)
        job = translated(book, fake)
        assert job.state == "bloqueado" and len(fake.calls) == 1 and "políticas" in job.error
        fake = FakeTransport(lambda n, texts, body: None if n == 0 else reply("", finish="safety"), say=spanish)
        job = translated(book, fake, wanted=order(profile="literario"), polish=False)
        assert job.state == "bloqueado" and len(fake.calls) == 2 and len(book.entries) >= 3, job.error
        book.place([("Long", ["The harbour. " * 70 + str(i) for i in range(80)])])
        fake = FakeTransport(lambda *args: reply("I cannot assist with that."))
        job = translated(book, fake)
        assert job.state == "bloqueado" and len(fake.calls) == 1 and not fake.calls[0]["paragraphs"]
