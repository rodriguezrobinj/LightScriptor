"""Lo que la traducción nunca puede perder ni dar por bueno: las siete regresiones de la auditoría (B1-B7). Cada una trae
el caso adverso y su control."""
import contextlib
import threading
import time

from lnc.motor import convert, translate

from tests.helpers import versioned_window
from tests.test_translation import wait_translation
from tests.translation_tools import ICON, FakeTransport, broken_disk, http_error, offline, reply

TMP = None
AI = "DeepSeek"


@contextlib.contextmanager
def translating(transport, fresh=True):
    """«Traducir» abierta sobre la novela de prueba, con una IA falsa de motor: (root, window, win, parts)."""
    from lnc.ventana import translation
    root, window = versioned_window()
    if fresh:
        translation.path(window.pdf).unlink(missing_ok=True)
    try:
        with offline(transport):
            win = window.translate_book()
            choose_ai(win.parts)
            yield root, window, win, win.parts
            transport.release()
            for each in window.translations_running():
                wait_translation(root, each)
    finally:
        transport.release()
        window.close()


def choose_ai(parts, src="es", dst="en"):
    parts["engine"].setCurrentIndex(parts["engine"].findText(AI))
    parts["engine"].activated.emit(parts["engine"].currentIndex())
    parts["key"].setText("clave-falsa")
    parts["src"].setCurrentIndex(parts["src"].findData(src))
    parts["dst"].setCurrentIndex(parts["dst"].findData(dst))


def pump(root, until, seconds=8):
    end = time.time() + seconds
    while not until() and time.time() < end:
        root.update()
        time.sleep(0.01)
    assert until(), "no llegó a pasar"


def row_with(table, text):
    return next(i for i in table.get_children() if text in table.set(i, "orig"))


def pick(root, table, iid):
    table.selection_set(iid)
    root.update()


FIRST = "fin del primer parrafo"


def test_b1_late_answer_never_overwrites_what_was_written_meanwhile():
    """Se corrige (o se borra) a mano un párrafo mientras la IA lo retraduce: lo escrito vale, y la respuesta tardía queda
    de alternativa. Una retraducción sin nada escrito después sí se pone."""
    from lnc.ventana import translation
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        table = parts["table"]
        parts["run"]()
        wait_translation(root, win)
        iid = row_with(table, FIRST)
        # Control: corregido antes de pedirla otra vez, la nueva manda
        pick(root, table, iid)
        parts["translation"].setPlainText("Corregido antes de pedirlo otra vez.")
        fake.script = lambda n, texts, body: {k: "OTRA:" + t for k, t in texts.items()}
        parts["run"](again=True)
        wait_translation(root, win)
        assert table.set(iid, "trans").startswith("OTRA:"), table.set(iid, "trans")

        fake.script = lambda n, texts, body: {k: "TARDE:" + t for k, t in texts.items()}
        arrived, go = fake.hold(FIRST)
        pick(root, table, iid)
        parts["run"](again=True)
        pump(root, arrived.is_set)
        parts["translation"].setPlainText("Escrito mientras llegaba.")
        go.set()
        wait_translation(root, win)
        assert table.set(iid, "trans") == "Escrito mientras llegaba.", table.set(iid, "trans")
        assert any(a["text"].startswith("TARDE:") for a in parts["alternatives"](iid)), "la respuesta tardía se perdió"

        # Borrada a mano mientras llega: no vuelve sola
        arrived.clear()
        go.clear()
        parts["run"](again=True)
        pump(root, arrived.is_set)
        parts["translation"].setPlainText("")
        go.set()
        wait_translation(root, win)
        assert table.set(iid, "trans") == "", table.set(iid, "trans")

        parts["translation"].setPlainText("La que vale.")
        parts["close"]()
        assert "La que vale." in [v["text"] for v in translation.read(window.pdf)["done"].values()]
        again = window.translate_book()
        assert again.parts["table"].set(iid, "trans") == "La que vale."
        again.parts["close"]()


def test_b1_retranslation_respects_an_edit_made_in_another_window():
    """La misma traducción abierta en otra ventana: lo que se corrige en ella mientras la primera retraduce, se queda."""
    from lnc.ventana import translation
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        table = parts["table"]
        parts["run"]()
        wait_translation(root, win)
        iid = row_with(table, FIRST)
        arrived, go = fake.hold(FIRST)
        fake.script = lambda n, texts, body: {k: "TARDE:" + t for k, t in texts.items()}
        pick(root, table, iid)
        parts["run"](again=True)
        pump(root, arrived.is_set)
        parts["close"]()  # solo se oculta: su lote sigue en camino
        window.translate_window = None  # como al volver a este libro desde otro: otra ventana, no la oculta
        other = window.translate_book()
        pick(root, other.parts["table"], iid)
        other.parts["translation"].setPlainText("Desde la otra ventana.")
        other.parts["step"](1)
        go.set()
        pump(root, lambda: not parts["work"]["thread"])
        root.update()
        assert other.parts["table"].set(iid, "trans") == "Desde la otra ventana.", other.parts["table"].set(iid, "trans")
        other.parts["close"]()
        texts = [v["text"] for v in translation.read(window.pdf)["done"].values()]
        assert "Desde la otra ventana." in texts and not any(t.startswith("TARDE:") for t in texts), texts


def test_b2_what_could_not_be_saved_is_said_kept_and_saved_later():
    """Disco lleno a mitad de libro: el aviso se queda, no se pide (ni se paga) nada más, cerrar no tira lo pendiente y,
    al volver el disco, se guarda exactamente lo que faltaba."""
    from unittest.mock import patch
    from lnc.ventana import translation
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        table, asked = parts["table"], []
        window.settings["translate"]["workers"] = 1  # de uno en uno: el segundo capítulo aún no ha salido
        # El disco se llena con la primera petición en camino
        fake.script = lambda n, texts, body: disk.enter_context(broken_disk())
        with contextlib.ExitStack() as disk, patch("lnc.ventana.translation.window.messagebox.askyesno",
                                                   lambda title, message, **_: asked.append(message) or False):
            parts["run"]()
            wait_translation(root, win)
            sent = len(fake.calls)
            total = sum(bool(translate.units(window.book, a, b)) for a, b, _ in window.translation_sections())
            assert sent < total, f"siguió pidiendo sin poder guardar: {sent} de {total}"
            notice = parts["notice"]
            assert not notice.isHidden() and "no se pudo guardar" in notice.text().lower(), notice.text()
            parts["search"].setText("x")  # lo demás de la ventana no borra el aviso
            parts["search"].clear()
            root.update()
            assert not notice.isHidden()
            parts["close"]()
            root.update()
            assert asked and win.isVisible(), "cerró sin guardar y sin preguntar"
        texts = {table.set(i, "trans") for i in table.get_children()} - {""}
        assert texts, "lo recibido debía seguir en la ventana"
        parts["retry_save"]()
        assert notice.isHidden(), notice.text()
        saved = {v["text"] for v in translation.read(window.pdf)["done"].values()}
        assert saved == texts, (saved, texts)
        parts["close"]()


def run_chapters(chapters, workers, transport):
    """Traduce esos capítulos ([[textos]]) sin ventana: (estado, Sink)."""
    from tests.test_translation_engine import chapters_of, order, run
    state, sink, _ = run(chapters_of([(texts[0], texts[1:]) for texts in chapters]), transport, wanted=order(workers=workers))
    return state, sink


def test_b3_a_global_failure_stops_what_has_not_started():
    """El capítulo A espera respuesta y el B dice que la clave no vale: C y D no llegan a pedirse. Antes se miraba en
    orden, y con A atascado salían todos."""
    fake = FakeTransport()
    arrived, go = fake.hold("Chapter A")

    def script(n, texts, body):
        if "Chapter B" in texts["1"]:
            assert arrived.wait(5)
            threading.Timer(0.3, go.set).start()
            raise http_error(401)

    fake.script = script
    state, sink = run_chapters([["Chapter A runs."], ["Chapter B runs."], ["Chapter C runs."], ["Chapter D runs."]], 2, fake)
    asked = " ".join(fake.texts)
    assert "Chapter C" not in asked and "Chapter D" not in asked, fake.texts
    assert state == "fallido" and any("clave" in str(e) for e in sink.errors), sink.errors
    assert "Chapter A" in " ".join(sink.done.values()), "lo que ya había llegado de A se guarda"


def test_b3_a_local_failure_leaves_the_other_chapters_alone():
    """Un párrafo que la IA no devuelve nunca para su capítulo, no los demás."""
    def script(n, texts, body):
        if any("Chapter A" in t for t in texts.values()):
            return {k: "" for k in texts}

    fake = FakeTransport(script)
    state, sink = run_chapters([["Chapter A runs."], ["Chapter B runs."], ["Chapter C runs."]], 1, fake)
    done = " ".join(sink.done.values())
    assert state == "parcial" and "Chapter B" in done and "Chapter C" in done, (state, done)
    assert sink.errors, "el fallo de A no se dijo"


def test_b4_the_estimate_counts_the_messages_that_are_sent():
    """Lo que la ventana dice que va a gastar es lo que suman sus mensajes, contados igual: instrucciones, glosario,
    capítulo de contexto y estructura incluidos. Antes contaba solo los párrafos."""
    import re
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        window.tr_glossary = [["reloj", "clock"], ["torre", "tower"]]
        parts["scope"].activated.emit(0)
        pump(root, lambda: "entrada ~" in parts["status"].text())  # se calcula en un hilo
        found = re.search(r"entrada ~([\d.]+)", parts["status"].text())
        parts["run"]()
        wait_translation(root, win)
        real = fake.tokens(translate.count_tokens)
        guess = int(found[1].replace(".", ""))
        assert real > 0 and abs(guess - real) <= 0.02 * real, (guess, real)


def test_b5_review_only_approves_what_it_understands():
    """Aprueban un objeto vacío y los párrafos que no nombra. Un problema sin corrección es un fallo; un número ajeno,
    un JSON cortado o una negativa dejan el párrafo sin revisar, sin partir el lote una y otra vez."""
    pairs = [("The clock struck twelve.", "El reloj dio las doce."), ("She left.", "Ella se fue.")]

    def ask(answer, finish="stop"):
        fake = FakeTransport(lambda n, texts, body: reply(answer, finish=finish))
        with offline(fake):
            return translate.review(AI, pairs, "en", "es", api_key="k"), len(fake.calls)

    assert ask({})[0] == [None, None]
    fixed = ask({"1": {"problem": "Sobra algo.", "fix": "Dieron las doce."}})[0]
    assert fixed == [{"problem": "Sobra algo.", "fix": "Dieron las doce."}, None], fixed
    bare = ask({"2": {"problem": "Falta quién se va."}})[0]
    assert bare[0] is None and bare[1] and bare[1]["problem"] == "Falta quién se va." and not bare[1]["fix"], bare
    for strange in ({"9": {"problem": "x", "fix": "y"}}, {"1": "mal"}, {"1": {"problem": 3, "fix": 4}}):
        got = ask(strange)[0]
        assert got[0] is False, (strange, got)
    assert ask('{"1": {"problem": "Falta')[0] == [False, False]
    assert ask({}, finish="length")[0] == [False, False], "cortada a medias no es un visto bueno"
    refused, calls = ask("I can't help with that.", finish="content_filter")
    assert refused == [False, False] and calls == 1, (refused, calls)


def test_b5_a_problem_without_fix_is_still_a_problem_after_reopening():
    """Guardado y vuelto a abrir, lo que la IA marcó sin dar corrección sigue «Con fallos», no «Revisado»."""
    from lnc.ventana import translation
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        table = parts["table"]
        parts["run"]()
        wait_translation(root, win)
        iid = row_with(table, FIRST)
        fake.script = lambda n, texts, body: {k: {"problem": "Falta una frase."} for k, v in texts.items()
                                              if FIRST in v["source"]}
        parts["review"]()
        wait_translation(root, win)
        assert table.set(iid, "state") == "Con fallos", table.set(iid, "state")
        pick(root, table, iid)
        assert "Falta una frase." in parts["doubt"].text() and parts["accept_btn"].isHidden(), parts["doubt"].text()
        parts["close"]()
        again = window.translate_book()
        assert again.parts["table"].set(iid, "state") == "Con fallos"
        again.parts["close"]()


def test_b5_an_unfinished_review_does_not_say_it_finished():
    """La red se cae a mitad de «Revisar con IA»: la ventana dice que quedó a medias, no «Revisión terminada»."""
    from unittest.mock import patch
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        parts["run"]()
        wait_translation(root, win)

        def script(n, texts, body):
            raise http_error(401)

        fake.script = script
        with patch("lnc.ventana.translation.jobs.messagebox.showerror"):
            parts["review"]()
            wait_translation(root, win)
        assert "terminada" not in parts["status"].text(), parts["status"].text()
        fake.script = lambda n, texts, body: {}
        parts["review"]()
        wait_translation(root, win)
        assert "Revisión terminada" in parts["status"].text(), parts["status"].text()


def test_b6_a_huge_paragraph_goes_in_parts_and_comes_back_whole():
    """Un párrafo de 27.000 letras (o uno japonés) no cabe en una petición: va por frases y vuelve entero, en orden y con
    sus cursivas cerradas. Si lo que no cabe es una nota, que no se puede partir, se explica sin enviarla."""
    most = 9000
    long_en = " ".join(f"The keeper counted bell number {n} and wrote it down." for n in range(520))
    middle = long_en.index("The keeper", len(long_en) // 2)
    long_en = long_en[:middle] + "<i>" + long_en[middle:] + "</i>"
    long_ja = "".join(f"鐘番は{n}番目の鐘を数えて書き留めた。" for n in range(1500))
    for text in (long_en, long_ja):
        assert len(text) > 25000, len(text)
        fake = FakeTransport(lambda n, texts, body: texts)  # devuelve lo mismo: se ve si falta o sobra algo
        with offline(fake), contextlib.suppress(KeyError):
            got = translate.translate(AI, ["Before.", text, "After."], "en", "fr", api_key="k")
        sizes = [len(t) for t in fake.texts]
        assert max(sizes) <= most, max(sizes)
        assert "".join(got[1].split()) == "".join(text.split()), "se perdió o se movió texto"
        assert got[0] == "Before." and got[2] == "After."
    fake = FakeTransport()
    note = "Word [Nota: " + "x" * 30000 + "] end."
    with offline(fake):
        try:
            translate.translate(AI, [note], "en", "es", api_key="k")
            said = ""
        except translate.TranslateError as e:
            said = str(e)
    assert "nota" in said and not fake.calls, (said, len(fake.calls))


def test_b7_icon_marks_that_do_not_match_are_seen():
    """⟦0⟧, un número que no existe, uno repetido o uno que falta: cada dibujo sale una sola vez y la traducción queda
    señalada. Un «⟦1⟧» escrito en un texto sin dibujos se conserva."""
    icons = [ICON.format(name) for name in ("QUFB", "QkJC")]
    source = f"Uno {icons[0]} dos {icons[1]} tres."
    hidden = translate._hide_icons(source)
    good = translate._show_icons(source, "One ⟦1⟧ two ⟦2⟧ three.")
    assert good == f"One {icons[0]} two {icons[1]} three.", good
    assert not translate.doubts(hidden, "One ⟦1⟧ two ⟦2⟧ three.", "en")
    for bad in ("One ⟦0⟧ two ⟦1⟧ ⟦2⟧.", "One ⟦1⟧ two ⟦9⟧ three.", "One ⟦1⟧ two ⟦1⟧ ⟦2⟧.", "One two three.", "⟦2⟧ only."):
        shown = translate._show_icons(source, bad)
        assert [shown.count(icon) for icon in icons] == [1, 1] and "⟦" not in shown, (bad, shown)
        assert any("dibujo" in d for d in translate.doubts(hidden, bad, "en")), bad
    assert translate._show_icons("Pone ⟦1⟧ en la pared.", "It says ⟦1⟧ on the wall.") == "It says ⟦1⟧ on the wall."
    assert not translate.doubts("Pone ⟦1⟧ en la pared.", "It says ⟦1⟧ on the wall.", "en")
    assert convert.ICON_TAG.search(source)
