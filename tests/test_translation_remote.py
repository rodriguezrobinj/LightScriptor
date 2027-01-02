"""Envíos aplazados (Message Batches) contra un servicio de mentira, y la cola de tomos de una serie."""
import contextlib
import json
import socket
from unittest.mock import patch

from lnc.motor import translate
from lnc.motor.translate import remote as service
from lnc.motor.translate.context import digest
from lnc.sesion.translation import jobs, remote, series_queue, store

from tests import test_translation_store as base
from tests.test_translation_store import BOOK, crash, hand, opened, order
from tests.translation_tools import FakeBatches, FakeTransport, http_error, offline, spanish

TMP = None
CLAUDE = {"engine": "Claude", "model": "claude-haiku-5-5", "profile": "economico"}


@contextlib.contextmanager
def place(name):
    base.TMP = TMP
    with base.place(name) as pdf:
        try:
            yield pdf
        finally:
            series_queue.close_all()


def small(**changes):
    """Un pedido con lotes de pocos párrafos, para que haya varios."""
    return order(**CLAUDE | {"letters": 500} | changes)


LONG = [(title, [*texts, *(f"{title}, line {n}: the bell rang {n} times over the sleeping town and nobody woke up, not even "
                           "the dogs that slept by the old well near the gate." for n in range(12))]) for title, texts in BOOK]


def test_deferred_batch_comes_back_to_its_paragraphs():
    """Se entrega de una vez y se puede cerrar la aplicación. Al recogerlo, desordenado y con repetidos, cada traducción va a su
    párrafo; lo que se escribió mientras tanto manda; lo que falló queda pendiente sin contarse como cobrado, y recogerlo otra vez
    no cambia nada. Nunca se pide dos veces lo que ya tiene el servicio, y la clave va solo a su dirección."""
    with place("aplazado") as pdf:
        fake = FakeBatches(spanish, outcome=lambda found: "expired" if any("Two, line 11" in t for t in found.values()) else
                           "succeeded")
        with fake.service():
            found = opened(pdf, LONG)
            ids = [p.id for p in found.places]
            sent = remote.send(found, small(), ids, "clave-falsa")
            assert sent.lots >= 4 and sent.paragraphs == len(ids) and 0 < sent.usd < .05, sent
            names = [r["custom_id"] for r in fake.sent["msgbatch_1"]]
            assert len(set(names)) == len(names) and all(len(n) <= 64 for n in names), names
            assert found.store.away() == set(ids) and found.unfinished() is None and not found.store.unknown()
            try:
                remote.send(found, small(), ids, "clave-falsa")
                raise AssertionError("se entregó dos veces lo mismo")
            except translate.TranslateError:
                pass
            crash()
            found = opened(pdf, LONG)
            job = remote.waiting(found)[0]
            now = remote.collect(found, job, "clave-falsa")
            assert not now["ended"] and now["counts"]["processing"] == sent.lots and not found.entries, now
            found.put({ids[1]: hand("Lo escribí yo.")})
            fake.finish()
            got = remote.collect(found, job, "clave-falsa")
            assert got["late"] == {ids[1]} and found.entries[ids[1]]["text"] == "Lo escribí yo.", got["late"]
            assert any(v["why"] == base.service.LATE for v in found.alternatives[ids[1]]), found.alternatives
            missing = set(ids) - set(found.entries)
            assert 0 < len(missing) < 8 and got["state"] == "parcial" and "24 horas" in next(iter(got["failed"])), got
            assert all(v["text"] == spanish(found.text[k]) for k, v in found.entries.items() if not v["hand"]), "desordenado"
            spent = found.store.spent(job["id"])
            data = small().capabilities.price
            good = sent.lots - 1
            assert spent["requests"] == sent.lots and spent["tokens"] == 150 * good, spent
            assert abs(spent["usd"] - good * (100 * data[0] + 50 * data[1]) / 2e6) < 1e-9, "a mitad de precio"
            before = dict(found.entries)
            assert not remote.waiting(found) and not remote.collect(found, job, "clave-falsa")["put"] and found.entries == before
            assert set(found.unfinished()[1]) == missing, "lo que falta se puede pedir de la forma normal"
        posts = [url for url, _ in fake.calls if url.endswith("/batches")]
        assert len(posts) == 1 and all(url.startswith("https://api.anthropic.com/v1/") for url, _ in fake.calls), fake.calls
        base.service.close_all()
        assert not [f for f in pdf.parent.rglob("*") if f.is_file() and b"clave-falsa" in f.read_bytes()]


def test_a_deferred_batch_that_may_have_arrived_is_not_sent_twice():
    """Si se corta al entregarlo no se reintenta: puede que el servicio lo tenga. Sus párrafos quedan «en duda» y cuentan por lo
    máximo. Si seguro que no llegó, no cuentan. Un tope que no alcanza no deja salir nada."""
    with place("dudoso") as pdf:
        found = opened(pdf, LONG)
        ids = [p.id for p in found.places]
        for error, lost in ((socket.timeout("timed out"), True), (http_error(529), False), (http_error(401), False)):
            fake = FakeBatches(fail=error)
            with fake.service():
                try:
                    remote.send(found, small(), ids, "k")
                    raise AssertionError("tenía que fallar")
                except translate.TranslateError:
                    pass
            last = found.store.jobs(1)[0]
            assert len(fake.calls) == 1 and (found.store.unknown() == set(ids)) == lost, (error, fake.calls)
            assert (last["spent"]["tokens"] > 1000) == lost and last["state"] == "fallido", last
            found.store.forget_unknown(set(ids))
        with offline():
            for limits in ({"usd": .0001}, {"requests": 2}, {"tokens": 900}):
                try:
                    remote.send(found, small(), ids, "k", limits)
                    raise AssertionError(f"salió con el tope {limits}")
                except translate.TranslateError as error:
                    assert error.kind == "presupuesto", error
        assert not service.available(order()) and not service.available(small(model="claude-inventado")), "solo lo que consta"


def test_a_deferred_batch_is_never_forgotten_nor_taken_by_another():
    """Mientras se entrega, sus párrafos ya no los puede pedir nadie más. Si no se puede apuntar que salió, se dice con su id y al
    volver quedan «en duda»; si lo que falla es apuntar que se recogió, no se espera para siempre. Sin base de datos no sale."""
    with place("entregas") as pdf:
        found = opened(pdf, LONG)
        ids = [p.id for p in found.places]
        fake, taken = FakeBatches(), []
        real = fake.post
        fake.post = lambda *args: taken.append(found.store.away()) or real(*args)
        with fake.service(), patch.object(found.store, "handed_over", side_effect=OSError("disco lleno")):
            try:
                remote.send(found, small(profile="equilibrado"), ids, "k")
                raise AssertionError("no se pudo apuntar y no se dijo")
            except translate.TranslateError as error:
                assert "msgbatch_1" in str(error), "sin su id no hay forma de buscarlo"
        assert taken == [set(ids)], "otra ventana o la cola de la serie los pagarían otra vez"
        assert not remote.waiting(found) and found.store.away() == set(ids)
        body = json.dumps(fake.sent["msgbatch_1"][0]["params"], ensure_ascii=False)
        said = json.dumps(digest(found.chapters(ids, "es")[0].texts), ensure_ascii=False)[1:-1]
        assert said in body, "falta el resumen que el perfil lleva"
        crash()
        found = opened(pdf, LONG)
        assert found.store.unknown() == set(ids) and not found.store.away(), "quizá se cobró: se pregunta antes de repetirlo"
        found.store.forget_unknown(set(ids))

        fake = FakeBatches()
        with fake.service():
            remote.send(found, small(), ids, "k")
            fake.finish()
            job = remote.waiting(found)[0]
            with patch.object(found.store, "end_job", side_effect=OSError("disco lleno")), contextlib.suppress(OSError):
                remote.collect(found, job, "k")
            assert set(found.entries) == set(ids) and remote.waiting(found)
            remote.collect(found, job, "k")
            assert not remote.waiting(found) and found.store.jobs(1)[0]["state"] == "terminado"
        found = base.service.open_book(pdf.with_name("otro.pdf"), True)  # «Guardar como antes»
        found.place(LONG)
        with offline():
            try:
                remote.send(found, small(), ids, "k")
                raise AssertionError("un envío que se perdería al cerrar el libro")
            except translate.TranslateError as error:
                assert "base de datos" in str(error), error


# La cola de una serie
STYLE = {"glossary": [], "style": {}, "series": "Serie de prueba"}


def queued(folder, volumes, **changes):
    """(cola, función que lee un tomo) de esos tomos: {nombre: [(título, [texto])]}, todos elegidos."""
    paths = {str(folder / f"{name}.pdf"): sections for name, sections in volumes.items()}
    queue = series_queue.open_queue("Serie de prueba")
    queue.arrange(paths)
    for volume in queue.volumes:
        volume.on = True
    vars(queue).update(changes)
    return queue, lambda path, stop: STYLE | {"sections": paths[path]}


def work_through(queue, load, fake, **changes):
    with offline(fake):
        queue.start(order(workers=1, **changes), "clave-falsa", load)
        queue.thread.join(20)
    assert not queue.active, "la cola no terminó"
    return [volume.state for volume in queue.volumes]


def tome(name, many=6):
    return [(f"Chapter {n}", [f"{name}, chapter {n}, line {i}: the bell rang over the sleeping town and nobody woke up at all."
                              for i in range(many)]) for n in range(2)]


def test_series_queue_continues_without_paying_twice():
    """Un tomo falla: los que lo esperan dicen a cuál, y los demás no se tocan. Al reabrir la aplicación la cola sigue por él y no
    vuelve a pedir nada de lo que ya llegó; lo gastado se suma aunque el archivo de la cola se quedara atrás. Ningún libro cambia
    y nada se aplica solo."""
    volumes = {name: tome(name) for name in ("Tomo 1", "Tomo 2", "Tomo 3")}
    with place("cola") as pdf:
        broken = [True]

        def script(n, texts, body):
            if broken[0] and any("Tomo 2, chapter 1" in t for t in texts.values()):
                raise http_error(400)

        fake = FakeTransport(script)
        queue, load = queued(pdf.parent, volumes)
        assert work_through(queue, load, fake) == [series_queue.DONE, series_queue.FAILED, series_queue.BLOCKED]
        assert "Tomo 2.pdf" in queue.volumes[2].why and queue.volumes[1].done == 6 and queue.volumes[1].why, queue.volumes
        assert not any("Tomo 3" in t for t in fake.texts), "se tradujo sin lo que se decide en el tomo que espera"
        first = queue.volumes[0]
        assert first.done == first.total == 12 and first.spent["requests"] and queue.spent()["requests"] == len(fake.calls)

        first.state, first.spent = series_queue.RUNNING, dict(series_queue.NOTHING)  # como tras un corte a mitad de tomo
        queue.save()
        series_queue.close_all()
        base.service.close_all()
        broken[0], paid = False, len(fake.calls)
        good = {t for call in fake.calls for t in call["paragraphs"].values() if "Tomo 2, chapter 1" not in t}
        queue, load = queued(pdf.parent, volumes)
        assert work_through(queue, load, fake) == [series_queue.DONE] * 3, queue.volumes
        again = {t for call in fake.calls[paid:] for t in call["paragraphs"].values()} & good
        assert not again and queue.spent()["requests"] == len(fake.calls), (again, queue.spent(), len(fake.calls))
        assert all(v["text"].startswith("ES:") for v in base.service.exchange.read(pdf.parent / "Tomo 3.pdf")["done"].values())
        assert not list(pdf.parent.glob("*.lnepub.json")), "la cola no toca las revisiones de los libros"


def test_series_queue_keeps_its_limits_and_pauses():
    """El tope de un tomo lo para a él; el de la serie, a todos, y nunca sale una petición de más. «Pausar» uno deja seguir a los
    otros si no se esperan; pausar la cola guarda lo que está en camino. La misma cola en otra aplicación no se abre."""
    volumes = {name: tome(name, 12) for name in ("Tomo A", "Tomo B", "Tomo C")}
    with place("politicas") as pdf:
        from tests.translation_tools import reply
        fake = FakeTransport(lambda *args: reply("", finish="content_filter"))
        queue, load = queued(pdf.parent, volumes, chain=False)
        states = work_through(queue, load, fake, letters=500)
        assert "políticas" in queue.error and len(fake.calls) == 1 and states[1] == series_queue.WAITING
    with place("topes") as pdf:
        fake = FakeTransport()
        queue, load = queued(pdf.parent, volumes, chain=False)
        queue.volumes[0].limits = {"requests": 1}
        queue.hold(queue.volumes[1], True)
        states = work_through(queue, load, fake, letters=500)
        assert states == [series_queue.FAILED, series_queue.PAUSED, series_queue.DONE], queue.volumes
        assert queue.volumes[0].spent["requests"] == 1 and "presupuesto de este trabajo" in queue.volumes[0].why and not queue.error
        assert not any("Tomo B" in t for t in fake.texts)

        queue.hold(queue.volumes[1], False)
        queue.volumes[0].limits, queue.limits = {}, {"requests": len(fake.calls) + 2}
        states, sent = work_through(queue, load, fake, letters=500), len(fake.calls)
        assert states[0] == series_queue.FAILED and states[1] == series_queue.WAITING and sent == queue.limits["requests"], (
            states, sent, queue.limits)
        assert "de la serie" in queue.error, queue.error

        queue.limits = {}
        arrived, go = fake.hold("Tomo B, chapter 0, line 0")
        with offline(fake):
            queue.start(order(workers=1, letters=500), "clave-falsa", load)
            assert arrived.wait(10)
            try:
                series_queue.Queue("Serie de prueba")
                raise AssertionError("dos aplicaciones con la misma cola")
            except store.Busy:
                pass
            queue.pause()
            go.set()
            queue.thread.join(10)
        middle = queue.volumes[1]
        assert middle.state == series_queue.PAUSED and 0 < middle.done < middle.total, middle
        assert work_through(queue, load, fake, letters=500) == [series_queue.DONE] * 3
        assert len(fake.texts) == len(set(fake.texts)), "algo se pidió dos veces"
        spent = queue.spent()["requests"]
        queue.arrange([queue.volumes[2].path])  # los otros dos se movieron de carpeta: lo que gastaron no vuelve al tope
        assert queue.spent()["requests"] == spent and [v.on for v in queue.volumes] == [False, False, True], queue.volumes
        queue.arrange([v.path for v in queue.volumes])
        assert not any(v.why for v in queue.volumes), queue.volumes


def test_series_queue_respects_what_happens_in_the_other_windows():
    """Un tomo con un envío aplazado sin recoger espera, no falla. Lo que se escribe a mano mientras se busca en otros tomos manda.
    Lo que se gasta al continuar un tomo desde su ventana cuenta en el tope de la serie."""
    volumes = {name: tome(name) for name in ("Tomo X", "Tomo Y")}
    with place("ventanas") as pdf:
        fake, batches = FakeTransport(), FakeBatches()
        queue, load = queued(pdf.parent, volumes, chain=False)
        first = base.service.open_book(queue.volumes[0].path)
        first.place(volumes["Tomo X"])
        with batches.service():
            remote.send(first, small(), [p.id for p in first.places], "k")

        def elsewhere(book, *_):
            k = book.places[1].id
            if book is not first:
                book.put({k: hand("A mano.")})
            return {k: hand("De otro tomo.") | {"hand": False}} if book is not first else {}

        queue.volumes[1].limits = {"requests": 1}
        with patch.object(series_queue, "known_elsewhere", elsewhere):
            states = work_through(queue, load, fake, letters=500)
        assert states == [series_queue.PAUSED, series_queue.FAILED] and "Consultar ahora" in queue.volumes[0].why, queue.volumes
        with contextlib.closing(base.service.open_book(queue.volumes[1].path)) as second:
            assert second.entries[second.places[1].id]["text"] == "A mano."
            second.place(volumes["Tomo Y"])
            last, ids = second.unfinished()
            before = len(fake.calls)
            with offline(fake):
                job = jobs.resume(second, last, order(workers=1), ids, "k", {})
                job.start()
                job.wait(20)
            assert len(fake.calls) > before
            queue._count(queue.volumes[1], second)
        assert queue.volumes[1].spent["requests"] == len(fake.calls), "gastado fuera del tope de la serie"


def test_deferred_refusal_keeps_other_results_without_resume():
    """Un rechazo remoto no pierde lo ya cobrado ni ofrece volver a enviar el lote."""
    with place("rechazado") as pdf:
        fake = FakeBatches(spanish)
        lines = fake.lines

        def blocked(url, headers):
            answers = lines(url, headers)
            row = json.loads(answers[0])
            row["result"]["message"].update(stop_reason="refusal", content=[])
            answers[0] = json.dumps(row)
            return answers

        fake.lines = blocked
        with fake.service():
            book = opened(pdf, LONG)
            ids = [p.id for p in book.places]
            remote.send(book, small(), ids, "k")
            fake.finish()
            result = remote.collect(book, remote.waiting(book)[0], "k")
            assert result["state"] == "bloqueado" and 0 < len(book.entries) < len(ids), result
            assert book.unfinished() is None and "políticas" in str(result["failed"])
