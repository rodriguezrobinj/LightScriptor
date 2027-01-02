"""La ventana «Traducir» sobre el servicio de sesión: variantes por aparición, continuar un trabajo, plan, historial y avisos."""
import json

from lnc.motor import convert, translate

from tests.test_translation import wait_translation
from tests.test_translation_protection import pick, pump, translating
from tests.translation_tools import FakeBatches, FakeTransport, http_error

TMP = None
TWICE = "—¿Estás listo de verdad, capitán?"


def twins(window):
    """Pone la misma frase en dos capítulos del libro abierto."""
    blocks = window.book.blocks
    first = next(n for n, b in enumerate(blocks) if b.kind == "p")
    blocks.insert(first + 1, convert.Block("p", 1, TWICE))
    blocks.append(convert.Block("p", 1, TWICE))


def test_window_translation_matching_another_original_keeps_it_pending():
    """Una traducción guardada no cuenta como aplicada en otro párrafo con ese mismo texto."""
    from lnc.sesion.translation import series_queue
    with translating(FakeTransport()) as (root, window, win, parts):
        table = parts["table"]
        first, other = [i for i in table.get_children() if window.book.blocks[int(i)].kind == "p"][:2]
        target = table.set(other, "orig")
        assert table.set(first, "orig") != target
        pick(root, table, first)
        parts["translation"].setPlainText(target)
        parts["close"]()
        win = window.translate_book()
        table = win.parts["table"]
        assert table.set(first, "trans") == target
        assert win.ui.rows[other][0] in series_queue.pending(win.ui.book)
        assert table.set(other, "state") == "Pendiente"


def test_window_same_sentence_keeps_two_translations():
    """La misma frase dicha por dos personajes admite dos traducciones: se guardan, vuelven al reabrir, se aplican cada una en
    su sitio y un solo Ctrl+Z las quita del libro. Con «Poner también en la otra igual» pasan a ser la misma. Cerrar la
    aplicación con una a medio escribir la guarda."""
    from lnc.ventana import translation
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        twins(window)
        parts["scope"].activated.emit(0)
        table = parts["table"]
        both = [i for i in table.get_children() if table.set(i, "orig") == TWICE]
        assert len(both) == 2, both
        for iid, text in zip(both, ("“Are you truly ready, captain?”", "“You sure you're ready, cap?”")):
            pick(root, table, iid)
            parts["translation"].setPlainText(text)
        parts["close"]()
        win = window.translate_book()
        parts, table = win.parts, win.parts["table"]
        said = [table.set(i, "trans") for i in both]
        assert said == ["“Are you truly ready, captain?”", "“You sure you're ready, cap?”"], said
        before, lang = [b.html for b in window.book.blocks], window.lang_var.get()
        parts["apply"]()
        now = [b.html for b in window.book.blocks]
        assert sum("truly ready" in t for t in now) == 1 and sum("ready, cap?" in t for t in now) == 1, now
        assert {table.set(i, "state") for i in both} == {"Aplicado"}
        window.undo()
        assert [b.html for b in window.book.blocks] == before and window.lang_var.get() == lang
        parts["scope"].activated.emit(0)  # como al volver a esta ventana
        pick(root, table, both[0])
        assert not win.ui.same_btn.isHidden()
        win.ui.same_btn.click()
        assert {table.set(i, "trans") for i in both} == {"“Are you truly ready, captain?”"}
        assert any("ready, cap?" in v["text"] for v in parts["alternatives"](both[1])), "la que había se perdió"
        parts["close"]()
        saved = [v["text"] for v in translation.read(window.pdf)["done"].values()]
        assert "“Are you truly ready, captain?”" in saved and not any("cap?" in text for text in saved), saved
        win = window.translate_book()
        pick(root, win.parts["table"], both[1])
        win.parts["translation"].setPlainText("Escrito al salir.")
    assert "Escrito al salir." in [v["text"] for v in translation.read(window.pdf)["done"].values()]


def test_window_continues_what_was_paused():
    """«Pausar» guarda lo que está en camino y no pide más; al reabrir, «Continuar» pide solo lo que falta y suma lo gastado."""
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        window.settings["translate"]["workers"] = 1
        table = parts["table"]
        arrived, go = fake.hold(table.set(table.get_children()[0], "orig")[:20].lstrip("# "))
        parts["run"]()
        pump(root, arrived.is_set)
        parts["run"]()  # el mismo botón, que ahora dice «Pausar»
        go.set()
        wait_translation(root, win)
        assert len(fake.calls) == 1 and "pausada" in parts["status"].text(), parts["status"].text()
        done = {table.set(i, "orig") for i in table.get_children() if table.set(i, "trans")}
        assert done, "lo que estaba en camino se guarda"
        parts["close"]()
        win = window.translate_book()
        parts, table = win.parts, win.parts["table"]
        assert not parts["resume_btn"].isHidden(), parts["status"].text()
        parts["resume"]()
        wait_translation(root, win)
        assert all(table.set(i, "trans") for i in table.get_children()) and parts["resume_btn"].isHidden()
        again = [t for call in fake.calls[1:] for t in call["paragraphs"].values() if t in done]
        assert not again, again
        jobs = win.ui.book.store.jobs()
        assert [job["state"] for job in jobs] == ["terminado", "pausado"], jobs
        assert jobs[0]["limits"]["before"]["requests"] == 1, jobs[0]["limits"]
        parts["close"]()


def test_window_plan_is_what_runs():
    """«Plan y presupuesto…»: lo que calcula es lo que sale; el tope de peticiones para el trabajo, y el historial lo cuenta. La
    casilla del capítulo entero de «Glosario y estilo…» es el perfil «Completo»."""
    from unittest.mock import patch
    from lnc.ventana.translation import plan_view
    from lnc.ventana.translation.history_view import show_history
    from lnc.ventana.translation.plan_view import show_plan
    fake, late, work_out = FakeTransport(), [], plan_view._work_out
    with translating(fake) as (root, window, win, parts):
        win.ui.remember()
        with patch.object(plan_view, "_work_out", lambda *args: late.append(args)):  # dos cálculos, y el viejo llega el último
            box = show_plan(win.ui).parts
            pump(root, lambda: late)
            box["profile"].setCurrentIndex(box["profile"].findData("literario"))
            pump(root, lambda: len(late) > 1)
        for args in reversed(late):
            work_out(*args)
        pump(root, lambda: "peticiones" in box["total"].text())
        win.plan_box.close()
        box = show_plan(win.ui).parts
        assert "api.deepseek.com" in box["where"].text(), box["where"].text()
        box["profile"].setCurrentIndex(box["profile"].findData("economico"))
        box["requests"].setValue(1)
        box["workers"].setValue(1)
        pump(root, lambda: "peticiones" in box["total"].text())
        lots = sum(int(box["table"].set(i, "requests")) for i in box["table"].get_children())
        assert lots >= 2, box["total"].text()
        box["accept"]()
        prefs = window.settings["translate"]
        assert (prefs["profile"], prefs["budget"]["requests"], prefs["chapter"]) == ("economico", 1, False), prefs
        assert prefs["models"]["DeepSeek"] and parts["key"].text() == "clave-falsa"
        with patch("lnc.ventana.translation.jobs.messagebox.showerror") as told:
            parts["run"]()
            wait_translation(root, win)
        assert len(fake.calls) == 1 and "presupuesto" in told.call_args[0][1], told.call_args
        assert "only as context" not in json.dumps(fake.calls[0]["body"]), "el perfil económico no manda el capítulo"
        history = show_history(win.ui).parts
        assert history["table"].set("0", "requests") == "1" and "presupuesto" in history["detail"].text(), history["detail"].text()
        by_chapter = [tuple(history["chapters"].set(i, c) for c in ("guardado", "fallo"))
                      for i in history["chapters"].get_children()]
        assert len(by_chapter) >= 2 and by_chapter[0][0] and any(not saved and failed for saved, failed in by_chapter), (
            by_chapter)
        win.history_box.close()
        prefs["budget"] = {}
        parts["resume"]()
        wait_translation(root, win)
        assert len(fake.calls) == lots, (len(fake.calls), lots)
        parts["glossary"]()
        assert not win.glossary_box["chapter"].isChecked()
        win.glossary_box["chapter"].setChecked(True)
        win.glossary_box["accept"]()
        assert translate.profile_name(prefs) == "completo"
        parts["close"]()


def test_window_deferred_batch_is_asked_for_and_collected():
    """«Envío aplazado»: apagado mientras no se marque; con un motor que no lo tiene se pregunta en vez de cobrar el precio normal
    sin decirlo. Con Claude enseña destino, plazo y tope y solo sale con un «sí»; lo entregado no se pide otra vez, y al reabrir
    se recoge desde el aviso. Uno que el servicio ya no tiene se puede dejar de esperar."""
    from unittest.mock import patch
    from lnc.sesion.translation import remote
    from lnc.ventana.translation.history_view import show_history
    from lnc.ventana.translation.plan_view import show_plan
    fake, batches = FakeTransport(), FakeBatches()
    with translating(fake) as (root, window, win, parts), batches.service(), patch(
            "lnc.ventana.translation.deferred.messagebox.askyesno", return_value=False) as asked:
        box = show_plan(win.ui).parts
        assert not box["deferred"].isChecked() and not box["deferred"].isEnabled(), "DeepSeek no tiene envíos aplazados"
        win.plan_box.close()
        window.settings["translate"]["deferred"] = True
        parts["run"]()
        assert "precio normal" in asked.call_args[0][1] and not fake.calls and not batches.calls, asked.call_args
        parts["engine"].setCurrentIndex(parts["engine"].findText("Claude"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("clave-falsa")
        asked.reset_mock()
        parts["run"]()
        pump(root, lambda: asked.called and parts["resume_btn"].isEnabled())
        said = asked.call_args[0][1]
        assert all(word in said for word in ("api.anthropic.com", "29 días", "24", "Costará como mucho")) and not batches.calls, said
        asked.return_value = True
        parts["run"]()
        pump(root, lambda: "Entregado" in parts["status"].text())
        with patch("lnc.ventana.translation.jobs.messagebox.showinfo") as told:
            parts["run"]()
        assert "dos veces" in told.call_args[0][1] and len(batches.sent) == 1, told.call_args
        parts["close"]()
        win = window.translate_book()
        parts, table = win.parts, win.parts["table"]
        assert "envío aplazado" in parts["notice"].text(), parts["notice"].text()
        win.ui.offer_remote()
        parts["work"]["remedy"]()
        pump(root, lambda: "aún trabaja" in parts["status"].text())
        batches.finish()
        parts["work"]["remedy"]()
        pump(root, lambda: "Recogido" in parts["status"].text())
        assert all(table.set(i, "trans") for i in table.get_children()) and not parts["notice"].text(), parts["status"].text()
        assert not fake.calls and not remote.waiting(win.ui.book)

        remote.send(win.ui.book, win.ui.order_for("translate"), [next(iter(win.ui.places))], "clave-falsa")
        win.ui.offer_remote()
        history = show_history(win.ui).parts
        assert not history["ask"].isHidden() and not history["stop"].isHidden()
        with patch.object(batches, "calls", batches.calls), patch(
                "lnc.motor.translate.transport._get", side_effect=http_error(404)), patch(
                "lnc.ventana.translation.deferred.messagebox.showerror"):
            history["ask"].click()
            pump(root, lambda: not parts["notice"].text())
        assert not remote.waiting(win.ui.book) and win.ui.book.store.unknown(), "se pregunta antes de volver a pagarlo"
        win.history_box.close()
        parts["close"]()


def test_window_says_what_is_missing_and_offers_it():
    """Un capítulo falla: su párrafo dice por qué, lo demás queda traducido y «Continuar» pide solo lo que faltó. Una traducción
    que llegó de otra copia se ve en «Por decidir»."""
    from unittest.mock import patch
    from lnc.sesion.translation import service
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        window.settings["translate"]["workers"] = 1
        table = parts["table"]
        bad = table.set(table.get_children()[-1], "orig").lstrip("# ")

        def script(n, texts, body):
            if bad in texts.values():
                raise http_error(400)

        fake.script = script
        with patch("lnc.ventana.translation.jobs.messagebox.showerror"):
            parts["run"]()
            wait_translation(root, win)
        missing = [i for i in table.get_children() if not table.set(i, "trans")]
        assert 0 < len(missing) < len(table.get_children()) and "a medias" in parts["status"].text(), parts["status"].text()
        pick(root, table, missing[-1])
        assert "Sin traducir" in parts["doubt"].text(), parts["doubt"].text()
        fake.script, sent = None, len(fake.calls)
        parts["resume"]()
        wait_translation(root, win)
        assert all(table.set(i, "trans") for i in table.get_children())
        asked = [t for call in fake.calls[sent:] for t in call["paragraphs"].values()]
        assert sorted(asked) == sorted(table.set(i, "orig").removeprefix("# ") for i in missing), asked

        iid = table.get_children()[0]
        k = win.ui.rows[iid][0]
        win.ui.put({}, late=[(k, win.ui.done[k] | {"text": "Otra manera.", "why": service.OTHER})])
        win.ui.refresh({k})
        assert parts["chips"]["decide"].isVisible() and parts["chips"]["decide"].text() == "Por decidir (1)"
        parts["chips"]["decide"].click()
        assert [i for i in table.get_children() if not table.rows[i].isHidden()] == [iid]
        pick(root, table, iid)
        win.ui.use_other(0)
        assert table.set(iid, "trans") == "Otra manera." and table.set(iid, "state") == "A mano"
        parts["close"]()


def test_window_canon_keeps_who_decided():
    """«Glosario y estilo…» dice qué propuso la IA y qué decidió una persona: corregirlo o «Confirmar» lo decide, y lo bloqueado
    no lo cambian ni la IA ni una importación. Una nota que la IA amplía vuelve a la de antes con un botón. Las fichas van con la
    revisión, llegan a la IA y se exportan."""
    from unittest.mock import patch
    from lnc.ventana.translation import glossary_view
    fake = FakeTransport()
    reply = {"glossary": {"Culto": "Cult", "Bosque": "Wood", "Torre": "Tower"},
             "characters": {"Teto": "traidora", "Liriel": "diosa", "Mira": "alta y seria"}}
    canon = window_file = None

    def states(grid):
        last = grid.columnCount() - 1
        return {grid.item(n, 0).text(): grid.item(n, last).text() for n in range(grid.rowCount())}

    with translating(fake) as (root, window, win, parts):
        parts["glossary"]()
        box = win.glossary_box
        box["add_term"]("Bosque", "Forest")
        n = box["add_person"]("Teto", "chica alegre, trata de usted a los mayores", {"gender": "mujer", "aliases": "la bruja"})
        mira = box["add_person"]("Mira", "alta")
        box["tabs"].setCurrentIndex(1)
        box["people"].selectRow(n)
        box["lock"]()
        with patch.object(glossary_view.translate.transport, "_post",
                          lambda *_: {"choices": [{"message": {"content": json.dumps(reply)}}]}):
            box["suggest"]()
            pump(root, lambda: "Liriel" in box["notes"]())
        assert states(box["people"]) == {"Teto": "Bloqueado", "Mira": "Propuesto por la IA", "Liriel": "Propuesto por la IA"}, (
            states(box["people"]))
        assert "chica alegre" in box["notes"]() and "traidora" not in box["notes"](), box["notes"]()
        assert ["Bosque", "Forest"] in box["pairs"]() and "2 cosas ya decididas siguen" in box["note"].text(), box["note"].text()
        assert "Mira: alta y seria" in box["notes"]()
        box["people"].selectRow(mira)
        box["undo"]()
        assert "Mira: alta\n" in box["notes"]() and states(box["people"])["Mira"] == "Aceptado", box["notes"]()
        box["terms"].item(1, 1).setText("Sect")  # corregir es decidir
        box["accept"]()
        state = window.review_state()
        assert state["tr_cards"] == {
            "terms": {"Torre": {"state": "propuesta"}},
            "people": {"Teto": {"gender": "mujer", "aliases": "la bruja", "state": "bloqueada"}, "Liriel": {"state": "propuesta"}},
        }, state["tr_cards"]
        style = win.ui.order_for("translate").style
        assert "Teto: mujer; también se le llama: la bruja; chica alegre" in style["notes"], style["notes"]

        parts["glossary"]()
        box = win.glossary_box
        box["tabs"].setCurrentIndex(1)
        for _ in range(10):
            root.update()
        people = box["people"]
        tall = [people.rowHeight(n) for n in range(people.rowCount())]
        people.resizeRowsToContents()
        assert tall == [people.rowHeight(n) for n in range(people.rowCount())], f"filas altísimas o notas cortadas: {tall}"
        box["tabs"].setCurrentIndex(0)
        box["terms"].selectRow(2)
        box["confirm"]()
        assert states(box["terms"]) == {"Bosque": "Aceptado", "Culto": "Aceptado", "Torre": "Aceptado"}, states(box["terms"])
        window_file = str(TMP / "canon.json")
        with patch.object(glossary_view.filedialog, "asksaveasfilename", lambda **_: window_file):
            box["export_canon"]()
        box["box"].close()
        canon = json.loads(open(window_file, encoding="utf-8").read())
        window.tr_glossary, window.tr_notes, window.tr_cards = [["Bosque", "Grove"]], "", {}
        parts["glossary"]()
        box = win.glossary_box
        with patch.object(glossary_view.filedialog, "askopenfilename", lambda **_: window_file):
            box["import_canon"]()
        assert ["Bosque", "Grove"] in box["pairs"]() and ["Culto", "Sect"] in box["pairs"](), box["pairs"]()
        assert states(box["people"])["Teto"] == "Bloqueado" and "5 entradas importadas. 1 ya estaba" in box["note"].text(), (
            states(box["people"]), box["note"].text())
        box["box"].close()
        parts["close"]()
    assert canon["terms"] and "clave-falsa" not in json.dumps(canon)


def test_window_series_queue_translates_what_the_window_shows():
    """«Traducir la serie…» lee cada tomo como lo dejó su revisión: los mismos capítulos, párrafos, glosario y personajes que su
    ventana «Traducir». Pregunta antes de empezar, no cambia el libro y, al abrirlo, está todo traducido sin pedir nada más."""
    from unittest.mock import patch
    from lnc.sesion import series as series_jobs
    from lnc.ventana import translation
    fake = FakeTransport()
    with translating(fake) as (root, window, win, parts):
        heads = window.section_heads()
        window.set_kind(str(heads[-1]), "Subtítulo", ask=False)
        window.tree.set(str(heads[0]), "title", "Otro nombre")
        window.series_var.set("Serie en cola")
        window.tr_glossary, window.tr_notes = [["párrafo", "paragraph"]], "Mira: directa"
        assert window.save_review()
        parts["scope"].activated.emit(0)
        ui, before = win.ui, [b.html for b in window.book.blocks]
        ui.remember()
        data = series_jobs.to_translate(str(window.pdf), "en")
        shown = [(title, [text for _, _, text in translate.units(window.book, a, b)]) for a, b, title in window.translation_sections()]
        assert data["sections"] == shown and [t for t, _ in shown] == ["Inicio del libro", "Otro nombre"], (data["sections"], shown)
        order = ui.order_for("translate")
        assert tuple(map(tuple, data["glossary"])) == order.glossary and data["glossary"] and data["style"]["notes"] == (
            order.style["notes"]) == "Mira: directa", (data, order)
        parts["close"]()

        with patch("lnc.ventana.translation.series_view.messagebox.askyesno", return_value=False) as asked:
            box = translation.show_queue(window, "Serie en cola", [window.pdf])
            queue, table = box.queue, box.parts["table"]
            assert translation.show_queue(window, "Serie en cola", []) is box and queue.volumes, "cerrar una soltaría la de la otra"
            with patch("lnc.ventana.translation.series_view.messagebox.showinfo") as told:
                box.parts["run"].click()
            assert told.called and not queue.active and not asked.called, "nada elegido: no hay nada que empezar"
            box.parts["include"].click()
            box.parts["own"].requests.setValue(500)
            box.parts["run"].click()
            assert "api.deepseek.com" in asked.call_args[0][1] and not queue.active and not fake.calls, asked.call_args
            asked.return_value = True
            box.parts["run"].click()
            pump(root, lambda: not queue.active, 30)
            pump(root, lambda: table.set(str(window.pdf), "state") == "Terminado")
        assert queue.volumes[0].limits["requests"] == 500 and queue.volumes[0].done == queue.volumes[0].total, queue.volumes
        assert [b.html for b in window.book.blocks] == before, "la cola cambió el libro"
        sent = len(fake.calls)
        box.parts["close"]()
        assert not translation.queues_running()
        win = window.translate_book()
        table = win.parts["table"]
        assert all(table.set(i, "trans") for i in table.get_children()) and len(fake.calls) == sent
        win.parts["close"]()


def test_permission_follows_the_provider_and_the_server():
    """Cambiar de destinatario invalida el permiso incluso dentro del mismo motor y en las recetas sin nadie delante."""
    from lnc.motor import privacy
    from lnc.ventana.app.privacy import PrivacyMixin

    owner = PrivacyMixin()
    name = "OpenCode (mis proveedores)"
    custom = next(k for k, v in translate.ENGINES.items() if v.get("custom"))
    site = "https://uno.ejemplo/v1"
    first = privacy.translation(name, model="uno/modelo")
    other = privacy.translation(name, model="dos/modelo")
    assert "«uno»" in first.to and "«dos»" in other.to
    owner.settings = {"sends": [first.key, privacy.translation(custom, site).key, privacy.grammar_check("custom", site).key]}
    assert owner.allowed(privacy.translation(name, model="uno/otro"))
    assert not owner.allowed(other)
    order = translate.Order(engine=name, model="uno/modelo", reviewer="dos/modelo", src="en", dst="es")
    both = privacy.for_order(order)
    assert not owner.allowed(both) and "«uno»" in both.to and "«dos»" in both.to
    local_order = translate.Order(engine=custom, base="http://localhost:11434/v1", model="local", reviewer="otro-cloud", src="en", dst="es")
    assert not owner.allowed(privacy.for_order(local_order))
    assert not owner.allowed(privacy.translation(name, model="uno/modelo", use="sinopsis"))
    free = "OpenCode (gratuitos)"
    assert privacy.translation(free, model="opencode/a-free").key != privacy.translation(free, model="opencode/b-free").key
    assert owner.allowed(privacy.translation(custom, "https://UNO.ejemplo:443/v1/"))
    for url in ("http://uno.ejemplo/v1", "https://uno.ejemplo:8443/v1", "https://uno.ejemplo/v2"):
        assert not owner.allowed(privacy.translation(custom, url))
        assert not owner.allowed(privacy.grammar_check("custom", url))
    remote = privacy.translation(custom, "https://usuario-934:clave-459@[2001:db8::1]:8080/privado-821?dato=secreto-572")
    assert "https://[2001:db8::1]:8080" in remote.to
    assert all(word not in remote.key + remote.notice for word in ("usuario-934", "clave-459", "privado-821", "secreto-572"))
    for url in ("http://[", "https://uno.ejemplo:pendiente"):
        assert not owner.allowed(privacy.translation(custom, url))
    assert privacy.translation(custom, "http://localhost:3001").key != privacy.translation(custom, "http://localhost:20128").key
    owner.settings = {"sends": [f"libro|{name}|", f"libro|{custom}|uno.ejemplo"]}
    assert not owner.allowed(first) and not owner.allowed(privacy.translation(custom, site))


def test_window_nothing_leaves_for_a_new_destination_without_asking():
    """La primera vez que el texto va a un servicio se pregunta, con a dónde va, qué cuesta y su política. Decir que no no envía nada, cambiar
    de motor vuelve a preguntar, y un modelo de este equipo no pregunta. Permitir el libro en uno no lo permite en otro ni sin nadie delante."""
    from unittest.mock import patch
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton, QTextBrowser
    from lnc.motor import privacy
    from lnc.qt import qtk
    from lnc.ventana import app, recipes
    from lnc.ventana.app.privacy import PrivacyMixin
    fake, asked, answer = FakeTransport(), [], [False]

    def use(parts, name, base="", model="modelo"):
        """Lo elegido en Opciones → Traducción."""
        prefs = win.ui.prefs
        prefs.update(engine=name, base=base)
        prefs["models"][name], prefs["keys"][name] = model, translate.kept_key("", "clave-falsa")
        parts["reload"]()
        return parts["hint"].text()
    real = qtk.messagebox.askyesno

    def ask(title, text, **kw):
        """El aviso de verdad: Intro sin leer es que no; para que sí hay que pulsar el botón."""
        def reply():
            box = QApplication.activeModalWidget()
            if answer[0]:
                next(b for b in box.buttons() if b.text() == "Sí").click()
            else:
                QTest.keyClick(box, Qt.Key.Key_Return)
        asked.append(text)
        qtk.after(50, reply)
        with patch.object(qtk._MessageBox, "_show", staticmethod(qtk._MessageBox._show.real)):
            return real(title, text, **kw)
    local = "Compatible con OpenAI (Ollama, LM Studio…)"
    with patch.object(app.App, "may_send", PrivacyMixin.may_send), translating(fake) as (root, window, win, parts), patch(
            "lnc.ventana.app.privacy.messagebox.askyesno", ask):
        window.settings.pop("sends", None)
        ids = [i for i in parts["table"].get_children() if window.book.blocks[int(i)].kind == "p"]
        parts["table"].selection_set(ids[0])

        def run():
            before, seen = len(asked), len(fake.calls)
            parts["run"](again=True)
            wait_translation(root, win)
            return len(asked) - before, len(fake.calls) - seen
        assert "A api.deepseek.com, por internet." in use(parts, "DeepSeek")
        assert run() == (1, 0), "dijo que no y salió texto"
        assert "A api.deepseek.com, por internet." in asked[-1] and "deepseek-privacy-policy" in asked[-1] and "Se paga" in asked[-1], asked[-1]
        answer[0] = True
        assert run()[0] == 1 and fake.calls and run()[0] == 0  # permitido una vez, no se repite
        answer[0] = False
        assert "openrouter.ai" in use(parts, "OpenRouter") and run() == (1, 0) and "openrouter.ai" in asked[-1]
        assert "No sale de él" in use(parts, local, "http://localhost:11434/v1") and run()[0] == 0
        assert "nube" in use(parts, local, "http://localhost:11434/v1", "gpt-oss:120b-cloud") and run() == (1, 0)
        assert "servidor.ejemplo" in use(parts, local, "https://servidor.ejemplo/v1") and run() == (1, 0)
        window.allow(privacy.translation(local, "https://servidor.ejemplo/v1"))
        assert ":8443" in use(parts, local, "https://servidor.ejemplo:8443/v1") and run() == (1, 0)
        window.allow(privacy.translation("OpenCode (mis proveedores)", model="uno/prueba"))
        assert "«dos»" in use(parts, "OpenCode (mis proveedores)", model="dos/prueba") and run() == (1, 0)
        use(parts, local, "https://servidor.ejemplo/v1")
        # La cola de recetas, por horario o carpeta vigilada: con un motor sin permitir, espera
        item = type("Item", (), {"state": recipes.engine.WAITING, "recipe": {"stages": ["traducir"]}})
        queue, started = type("Queue", (), {"items": [item]}), []
        with patch.object(recipes, "start", started.append):
            for name, runs in (("OpenRouter", 0), ("DeepSeek", 1)):
                with patch.object(recipes, "flow_of", lambda *_, name=name: privacy.translation(name)):
                    recipes.start_alone(window, queue)
                assert len(started) == runs, name
        window.show_privacy()
        shown = window.privacy_window.findChild(QTextBrowser).toPlainText()
        assert "servidor.ejemplo" in shown and "WebDAV" in shown and "LanguageTool" in shown
        next(b for b in window.privacy_window.findChildren(QPushButton) if b.text().startswith("Volver a preguntar")).click()
        window.privacy_window.close()
        use(parts, "DeepSeek")
        assert run() == (1, 0)


def test_engine_terms_and_destinations():
    """Las fichas viajan con la aplicación y el permiso se refiere al destino real, sin repetir secretos."""
    from PySide6.QtWidgets import QComboBox, QTextBrowser
    from lnc.motor import privacy
    from lnc.motor.translate import conditions
    built_in = {name for name, info in translate.ENGINES.items() if not info["kind"].startswith(translate.PLUGIN)}
    assert built_in == set(conditions.ENGINES)
    for name, card in conditions.ENGINES.items():
        assert all((card.use, card.cost, card.credit, card.data, card.terms, card.warning))
        assert all(link.startswith("https://") for _, link in card.sources)
        assert card.warning in privacy.translation(name).notice
    free = privacy.translation("DeepL", api_key="prueba-secreta:fx ")
    paid = privacy.translation("DeepL", api_key="prueba-secreta")
    assert (free.to, paid.to) == ("A api-free.deepl.com, por internet.", "A api.deepl.com, por internet.")
    assert free.key != paid.key and "prueba-secreta" not in repr((free, paid))
    assert "60.000" in privacy.translation("DeepSeek").data
    assert "60.000" not in privacy.translation("DeepSeek", data="La sinopsis.", use="sinopsis").notice
    assert "60.000" not in free.data
    with translating(FakeTransport()) as (_, window, _, _):
        window.show_engine_terms()
        win = window.engine_terms_window
        choose, page = win.findChild(QComboBox), win.findChild(QTextBrowser)
        for name, card in conditions.ENGINES.items():
            choose.setCurrentText(name)
            assert card.warning in page.toPlainText() and conditions.REVIEWED in page.toPlainText()
            assert card.terms in page.toHtml()
        win.close()


def test_applied_credits_persist_and_can_cancel_export():
    """Cambiar de motor, corregir y volver a abrir no borra la procedencia. Un borrador sin aplicar no reclama créditos."""
    from unittest.mock import patch
    from lnc.motor.translate import conditions
    from lnc.sesion.translation import exchange
    from lnc.ventana import publication, versions
    with translating(FakeTransport()) as (root, window, win, parts):
        table = parts["table"]
        first, second = [i for i in table.get_children() if window.book.blocks[int(i)].kind == "p"][:2]
        a, b = (win.ui.rows[i][0] for i in (first, second))
        book = win.ui.book
        book.languages(win.ui.src.currentData(), win.ui.dst.currentData())
        win.ui.put({a: book._entry(a, "El viento del norte.", {"engine": "Google Cloud (clave)"}),
                    b: book._entry(b, "La campana.", {"engine": "DeepL"})})
        assert not publication.applied_engines(window)
        pick(root, table, first)
        assert not win.ui.credit.isHidden() and not win.ui.credit.pixmap().isNull()
        pick(root, table, second)
        assert not win.ui.credit.isHidden() and win.ui.credit.text() == "DeepL · DeepL.com"
        parts["translation"].setPlainText("Sonó la campana.")
        parts["apply"]()
        assert exchange.read(window.pdf)["done"][b]["engine"] == "DeepL"
        assert publication.applied_engines(window) == {"DeepL", "Google Cloud (clave)"}
        saved = json.loads(json.dumps(window.review_state()))
        assert set(saved["translation_origins"]) == {"DeepL", "Google Cloud (clave)"}
        assert "campana" not in str(saved["translation_origins"])
        compared = "".join(text for line in versions._data_changes({}, saved) for text, _ in line)
        assert "DeepL (1), Google Cloud (clave) (1)" in compared, compared
        window.settings["preflight"] = False
        with patch.object(publication.messagebox, "askyesno", return_value=False) as ask:
            assert not publication.ready(window, ".html")
            assert all(conditions.ENGINES[name].credit in ask.call_args.args[1] for name in ("DeepL", "Google Cloud (clave)"))
            assert ask.call_args.kwargs["careful"]
        window.undo()
        assert not publication.applied_engines(window)
        parts["close"]()
        window.translation_origins.clear()
        assert window.load_review(saved)
        assert publication.applied_engines(window) == {"DeepL", "Google Cloud (clave)"}


def test_window_blind_profiles_reveals_only_after_scoring():
    """La hoja se abre desde Traducir y mantiene el anonimato hasta la última valoración."""
    from unittest.mock import patch
    from PySide6.QtWidgets import QDialog, QFileDialog, QMenu, QPushButton, QSpinBox, QTextBrowser
    sample = TMP / "muestra.json"
    sample.write_text(json.dumps({"original": ["Hello"], "profiles": {k: ["Hola"] for k in translate.PROFILES}}), "utf-8")
    with translating(FakeTransport()) as (root, window, win, parts):
        action = next(a for menu in win.findChildren(QMenu) for a in menu.actions() if "a ciegas" in a.text())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(sample), "")):
            action.trigger()
        root.update()
        dialog = win.findChild(QDialog, "blindProfiles")
        page = dialog.findChild(QTextBrowser)
        button = dialog.findChild(QPushButton, "nextRating")
        for _ in range(4):
            assert "Hola" in page.toPlainText() and "Completo" not in page.toPlainText()
            assert not button.isEnabled()
            for box in dialog.findChildren(QSpinBox):
                box.setValue(4)
            button.click()
            root.update()
        assert "Completo" in page.toPlainText() and "4,00" in page.toPlainText()
        dialog.close()


def test_window_refusal_stops_and_does_not_offer_resume():
    """Al reabrir, el bloqueo no se presenta como un trabajo pendiente de reanudar."""
    from unittest.mock import patch
    from lnc.qt.qtk import messagebox
    from tests.translation_tools import reply

    fake = FakeTransport(lambda *args: reply("", finish="content_filter"))
    with translating(fake) as (root, window, win, parts), patch.object(messagebox, "showerror") as warning:
        window.settings["translate"]["workers"] = 1
        parts["run"]()
        wait_translation(root, win)
        assert len(fake.calls) == 1 and "políticas" in str(warning.call_args)
        assert "detenidos" in parts["status"].text()
        parts["close"]()
        win = window.translate_book()
        assert win.parts["resume_btn"].isHidden() and len(fake.calls) == 1
