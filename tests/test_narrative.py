"""La historia: quién habla, qué se propone y con qué prueba, qué no casa y qué puede saber cada capítulo."""
import json
from pathlib import Path
from unittest.mock import patch

from lnc.motor import convert, dialogue, translate
from lnc.motor.series import bible, narrative as story

TMP = None

CAST = {"Rem": ("Rem", "レム"), "Subaru": ("Subaru",), "Emilia": ("Emilia",)}


def test_dialogue_says_who_speaks_or_that_it_does_not_know():
    split = dialogue.split
    assert split("—Hola —dijo Rem—. Adiós, Subaru.") == [("diálogo", "Hola"), ("narración", "dijo Rem"), ("diálogo", "Adiós, Subaru.")]
    assert split("—¿Tú? —Rem bajó la voz.") == [("diálogo", "¿Tú?"), ("narración", "Rem bajó la voz.")]
    assert split("“Wait,” said Emilia. “Not yet.”") == [("diálogo", "Wait,"), ("narración", "said Emilia."), ("diálogo", "Not yet.")]
    assert split("「待って」とレムは言った。")[0] == ("diálogo", "待って") and split("Era el llamado «Rey» de la torre.") == []
    assert split("El guardián —un anciano— subió.") == []
    text = ["—Hola —dijo Rem.", "—Buenas —contestó Subaru a Emilia.", "—¿Vienes?", "—Voy.", "La noche cayó.", "Emilia se volvió hacia ellos:",
            "—Silencio.", "Pasó un año.", "Nevó.", "Llovió.", "Volvió el sol.", "—¿Hay alguien?"]
    lines = dialogue.attribute(list(enumerate(text)), CAST)
    assert [(x.speaker, x.sure) for x in lines] == [("Rem", .95), ("Subaru", .95), ("Rem", .4), ("Subaru", .4), ("Emilia", .85), ("", 0.0)]
    fixed = dialogue.attribute(list(enumerate(text)), CAST, {2: "Emilia", 3: ""})
    assert [x.speaker for x in fixed][:4] == ["Rem", "Subaru", "Emilia", ""]
    marks = dialogue.spots(list(enumerate(text)))
    assert dialogue.spots(list(enumerate(["Nuevo.", *text])))[3] == marks[2]  # lo corregido encuentra su línea aunque entre un párrafo


def test_story_proposals_carry_their_proof():
    chapters = [("Uno", ["Rem tenía diecisiete años y los ojos azules. Subaru la miró.", "Rem es la hermana menor de Emilia, dijo alguien."]),
                ("Dos", ["Un hombre de 40 años pasó de largo.", "Aquel invierno, Subaru murió en la nieve."])]
    found = story.scan(chapters, CAST)
    said = {(r["subject"], r.get("attribute", ""), r.get("value", ""), r["chapter"]) for r in found}
    assert {("Rem", "edad", "17", "Uno"), ("Rem", "ojos", "azules", "Uno"), ("Subaru", "estado", "muerto", "Dos")} <= said, said
    assert [(r["subject"], r["other"], r["fact"]) for r in found if r["kind"] == "Relación"] == [("Rem", "Emilia", "Es hermana de Emilia")]
    assert not any(r.get("value") == "40" for r in found)  # no se sabe de quién se habla
    texts = {title: " ".join(p) for title, p in chapters}
    assert all(r["state"] == bible.PROPOSED and not r["share"] and story.proves(r["fragment"], texts[r["chapter"]]) for r in found)
    assert story.scan(chapters, CAST, [dict(r, state=bible.REJECTED) for r in found]) == []  # lo rechazado no vuelve


def test_story_ai_facts_without_a_quote_in_the_text_are_dropped():
    fact = {"kind": "event", "subject": "Rem", "other": "", "attribute": "", "value": "", "moment": "día 3", "fact": "Rem abre la puerta.",
            "quote": "Rem opened the old door"}
    reply = json.dumps({"facts": [fact, fact | {"fact": "Rem es la princesa.", "quote": "Rem is the princess"}, fact | {"subject": "Nadie"}, "x",
                                  fact | {"kind": "character", "attribute": "age", "value": "17", "fact": "Tiene 17 años."}]})
    asked = []
    with patch("lnc.motor.translate.tasks._chat", lambda *a, **k: asked.append(a) or reply):
        found, lost = translate.extract("DeepSeek", "Uno", ["That night, Rem opened the old door."], "en", "k", "m", "", [
            {"subject": "Rem", "fact": "SABIDO", "kind": "Personaje", "attribute": "", "value": ""}])
    assert [(r["kind"], r["subject"], r["fact"], r["state"], r.get("moment")) for r in found] == [
        ("Suceso", "Rem", "Rem abre la puerta.", bible.PROPOSED, "día 3"), ("Personaje", "Rem", "Tiene 17 años.", bible.PROPOSED, "día 3")]
    assert lost == 3 and "SABIDO" in asked[0][2]


def _row(fact, **more):
    return {"kind": "Personaje", "subject": "Rem", "fact": fact, "share": True, "chapter": "", "source": bible.FACT, "when": bible.NOW, "volume": "1",
            "state": "", "fragment": "", "aliases": "", "other": "", "attribute": "", "value": "", "moment": ""} | more


def test_story_contradictions_tell_errors_from_changes():
    sections = [("Uno", "a"), ("Dos", "b"), ("Tres", "c")]

    def told(*rows, lines=()):
        return [(c["kind"], c["level"]) for c in story.contradictions(story.ordered(rows, sections), lines, sections)]
    age = lambda n, ch, **m: _row("edad", attribute="edad", value=str(n), chapter=ch, **m)  # noqa: E731
    assert told(age(17, "Uno"), age(18, "Dos")) == [] and told(age(18, "Dos"), age(17, "Uno")) == []  # manda el capítulo, no el orden de apuntarlo
    assert told(age(18, "Uno"), age(17, "Dos")) == [("Tiempo", story.ERROR)]
    eyes = lambda c, ch, **m: _row("ojos", attribute="ojos", value=c, chapter=ch, **m)  # noqa: E731
    assert told(eyes("azules", "Uno"), eyes("verdes", "Tres")) == [("Aspecto", story.ERROR)]
    assert told(eyes("azules", "Uno"), eyes("verdes", "Tres", meant=True)) == []
    mood = lambda c, ch: _row("es", attribute="carácter", value=c, chapter=ch)  # noqa: E731
    assert told(mood("tímida", "Uno"), mood("cruel", "Dos")) == [("Personalidad", story.LOOK)]
    assert told(_row("a", moment="día 5", chapter="Uno"), _row("b", moment="día 2", chapter="Dos")) == [("Tiempo", story.LOOK)]
    dead = _row("Muere", attribute="estado", value="muerta", chapter="Dos")
    speaks = [(2, dialogue.Line(9, [("diálogo", "Hola")], "Rem", .95))]
    assert told(dead, lines=speaks) == [("Tiempo", story.ERROR)] and told(dead, lines=[(1, speaks[0][1])]) == []
    assert told(dead, _row("Revive", attribute="estado", value="viva", chapter="Tres", meant=True), lines=speaks) == []
    formal = [(n, dialogue.Line(n, [("diálogo", "¿Usted viene?" if n < 10 else "¿Tú vienes?")], "Rem", .95)) for n in range(20)]
    assert told(lines=[(n // 10, line) for n, line in formal]) == [("Forma de hablar", story.LOOK)]


def test_story_later_reveal_never_reaches_an_earlier_request():
    """Con el libro entero abierto, el capítulo 1 no puede saber lo que se revela en el 2; el 3, sí."""
    from lnc.motor.translate import Chapter, Order, Unit
    sections = [("One", "Rem opened the door."), ("Two", "Rem was the princess all along."), ("Three", "Rem sat on the throne.")]
    timeline = [{"kind": "Suceso", "subject": "Rem", "fact": "REVELACIÓN", "chapter": "Two", "fragment": "Rem was the princess all along", "share": True},
                {"kind": "Suceso", "subject": "Rem", "fact": "PROPUESTA", "chapter": "One", "share": True, "state": "propuesta"},
                {"kind": "Suceso", "subject": "Rem", "fact": "PRIVADO", "chapter": "One", "share": False},
                {"kind": "Suceso", "subject": "Rem", "fact": "SIN SITIO", "chapter": "Nine", "share": True},
                # el capítulo apuntado va antes que su prueba: vale el de más tarde
                {"kind": "Suceso", "subject": "Rem", "fact": "MAL APUNTADO", "chapter": "One", "fragment": "Rem sat on the throne", "share": True}]
    order = Order("DeepSeek", "en", "es", style={"notes": "", "dated": story.dated(timeline, sections)})
    chapters = [Chapter(str(n), title, (Unit(f"u{n}", text),), ((f"u{n}", text),)) for n, (title, text) in enumerate(sections)]
    sent = []

    def chat(name, engine, system, user, *a, **k):
        sent.append(system + user + str(a))
        return json.dumps({"1": "x"})
    with patch("lnc.motor.translate.tasks._chat", chat):
        plan = translate.build(order, chapters)
        for lot in plan.lots:
            glossary, before, style = translate.plan.lot_inputs(order, lot)
            translate.attempt("DeepSeek", [u.text for u in lot.units], "en", "es", "k", "m", "", glossary, before, style, polish=False)
    assert ["REVELACIÓN" in s for s in sent] == [False, False, True], sent
    assert not any(w in s for s in sent for w in ("PROPUESTA", "PRIVADO", "SIN SITIO", "MAL APUNTADO"))


def test_story_window_approves_with_proof_and_feeds_the_assistant():
    from lnc.ventana import narrative
    from tests.helpers import visible_window
    book = Path(TMP) / "historia.md"
    talk = "\n\n".join(f"—¿Usted cree que {w} va a llegar? —preguntó Rem." for w in "uno dos tres cuatro cinco seis siete ocho nueve".split())
    book.write_text(f"# Uno\n\nRem tenía diecisiete años cuando llegó Subaru.\n\n{talk}\n\n# Dos\n\nRem es la hermana de Emilia, y Emilia lo sabe.\n\n"
                    "# Tres\n\nAl final, Rem tenía dieciséis años otra vez.\n", "utf-8")
    root, app = visible_window()
    app.pdf = book
    app.show_book(convert.analyze(book))
    app.tr_notes = "Rem: criada\nEmilia: elfa\nSubaru: chico"
    win = narrative.show(app)
    win.scan()
    shown = [win.facts.topLevelItem(n) for n in range(win.facts.topLevelItemCount())]
    assert shown and app.timeline == [] and win.times.topLevelItemCount() == 0  # proponer no aprueba
    win.share.setChecked(True)
    for item in shown:
        item.setSelected(item.text(3) != "Aparece por primera vez")
    win.decide(True)
    assert win.times.topLevelItemCount() == 3 and win.links.topLevelItem(0).text(1) == "Emilia"
    clash = [win.clashes.topLevelItem(n).text(2) for n in range(win.clashes.topLevelItemCount())]
    assert clash == ["cumple años hacia atrás, de 17 a 16"]
    win.upto.setCurrentIndex(2)  # hasta «Uno» y «Dos»: ni la edad del final ni su aviso
    assert win.times.topLevelItemCount() == 2 and win.clashes.topLevelItemCount() == 0
    win.upto.setCurrentIndex(0)
    win.accept_change()
    assert win.clashes.topLevelItemCount() == 0
    win.voices.setCurrentItem(win.voices.topLevelItem(0))
    win.save_voice()
    win.set_speaker(win.lines[0][1].block, "Emilia")
    win.accept()
    assert "usted" in app.tr_cards["people"]["Rem"]["manner"] and len([r for r in app.timeline if not r.get("state")]) == 3
    # el asistente sabe en cada capítulo lo de antes, no lo de después
    starts = [start for start, _, _ in app.translation_sections()][-3:]
    known = [" ".join(narrative.assistant_notes(app, start, "Rem y Emilia")) for start in starts]
    assert ["17" in k for k in known] == [False, True, True] and ["hermana" in k for k in known] == [False, False, True]
    saved = app.review_state()
    app.load_review(saved)
    assert list(app.speakers.values()) == ["Emilia"] and narrative.spoken(app)[0][1].speaker == "Emilia"
    app.close()
