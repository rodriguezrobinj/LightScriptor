"""Biblia de serie: qué se reconoce, qué llega al traductor y qué se guarda al editar, confirmar, rechazar y exportar."""
import csv
import json
from pathlib import Path
from unittest.mock import patch

from lnc.motor import convert, series, translate
from lnc.motor.series import bible
from lnc.motor.series.catalog import digest

TMP = None


def test_bible_names_are_whole_words_in_any_script():
    yes = [("Ana", "—Hola, ana."), ("Ana", "Ana's"), ("Lía Sol", "vio a LÍA SOL."), ("スバル", "ナツキ・スバルは"), ("空", "空は笑った"),
           ("昴", "昴様、お茶です"), ("さくら", "そのさくらが"), ("Rem", "レムとＲｅｍさん"), ("レム", "ﾚﾑが来た"), ("萧炎", "萧炎说道"), ("민수", "민수는 갔다")]
    no = [("Ana", "Anatomía y Susana"), ("空", "空気を読む"), ("空", "青空"), ("京都", "東京都の"), ("レム", "ハーレムの"), ("ゆき", "きゆきの"),
          ("炎", "萧炎说道"), ("", "nada")]
    assert not [p for p in yes if not bible.appears(*p)] and not [p for p in no if bible.appears(*p)]


def _record(*states):
    refs = tuple(series.VolumeRef(str(Path(TMP) / f"b{n}.txt"), volume=str(s.get("volume", ""))) for n, s in enumerate(states))
    return series.SeriesRecord("serie", "Serie", volumes=refs, digests={
        series.path_key(r.path): digest({"lang": "es"} | s) for r, s in zip(refs, states)}), [r.path for r in refs]


def _fact(fact, subject="空", **more):
    return {"kind": "Personaje", "subject": subject, "fact": fact, "share": True} | more


def test_bible_context_leaves_out_private_unconfirmed_and_future():
    record, paths = _record(
        {"volume": "1", "timeline": [_fact("viejo"), _fact("PRIVADO", "Mira", share=False)]},
        {"volume": "2", "timeline": [_fact("es piloto", aliases="Sora, ソラ"), _fact("tiene una hermana", aliases="Sora"),
                                     _fact("PROPUESTO", "Mira", state="propuesta"), _fact("RECHAZADO", "Mira", state="rechazada")],
         "tr_glossary": [["魔剣", "PROPUESTA"], ["城", "castillo"]], "tr_notes": "Lin: PROPUESTA",
         "tr_cards": {"terms": {"魔剣": {"state": "propuesta", "kind": "PROPUESTA"}}, "people": {"Lin": {"state": "propuesta", "gender": "PROPUESTA"}}}},
        {"volume": "3"}, {"volume": "4", "timeline": [_fact("FUTURO")]}, {"volume": "Extra 1", "timeline": [_fact("SIN ORDEN")]},
        {"volume": "", "timeline": [_fact("SIN ORDEN")]})

    def told(text, volume="3"):
        found = translate.from_series(record, paths[2], volume, text, "es")
        return found.notes(""), found.glossary([])
    notes, glossary = told("空は城で魔剣を見た。 Mira, Lin")
    assert "es piloto" in notes and "tiene una hermana" in notes and "viejo" not in notes  # del mismo tomo, los dos: no se sabe cuál va después
    assert glossary == [["城", "castillo"]]
    assert not [w for w in ("PRIVADO", "PROPUEST", "RECHAZADO", "FUTURO", "SIN ORDEN") if w in notes], notes
    assert "es piloto" in told("Sora llegó.")[0]  # por otro nombre
    assert "piloto" not in told("空気")[0] and "piloto" not in told("空は", "")[0]  # otra palabra; y un tomo sin número
    when = {r["volume"]: r["when"] for r in bible.everything(record, paths[2], "3", {}, [_fact("hoy")])}
    assert when == {"1": "anterior", "2": "anterior", "3": "actual", "4": "posterior", "Extra 1": "sin orden"} | {
        k: "sin orden" for k in when if k not in ("1", "2", "3", "4")}
    seen = bible.find(bible.everything(record, paths[2], "3", {}, []))
    assert "FUTURO" not in str(seen) and "SIN ORDEN" not in str(seen)


def test_bible_context_knows_who_is_meant():
    """A la petición llegan los hechos de quien se nombra, aunque sea por su nombre de pila, con otro apóstrofo o entre dos líneas, y no
    los de quien solo se le parece."""
    def told(text, *names):
        rows = [("1", _fact(f"dato {n}", name)) for n, name in enumerate(names)]
        return {line.split(":")[0] for line in bible.context(rows, text)}
    pair = ("Kaito Tanaka", "Mei Tanaka")
    assert told("Kaito sonrió.", *pair) == {"Kaito Tanaka"} and not told("Los Tanaka sonrieron.", *pair)  # el apellido es de los dos
    assert told("Ana María entró.", "Ana", "Ana María") == {"Ana María"}
    assert told("Ana María entró y Ana salió.", "Ana", "Ana María") == {"Ana", "Ana María"}
    assert not told("El rey de otra casa.", "Rey Aldo", "Mira de Lunaria")
    assert not told("Ayer Kenji Tanaka calló y Ana Mariana salió.", "Kaito Tanaka", "Ana María") and told("Tanaka calló.", "Kaito Tanaka")
    assert told("vino Ana\nMaría con D’Artagnan y Jose\u0301", "Ana María", "D'Artagnan", "José") == {"Ana María", "D'Artagnan", "José"}
    assert told("りんは笑った。田中部長とスバルが来た。", "りん", "田中", "ナツキ・スバル") == {"りん", "田中", "ナツキ・スバル"}
    assert not told("りんごを食べた。", "りん")


def test_bible_edits_cards_and_facts_in_their_place():
    vocab = {"tr_glossary": [["Gate", "Puerta"], ["Key", "Llave"], ["Sea", "Mar"]], "tr_notes": "Tono ligero\nMira: seria\nRook: ladrón",
             "tr_cards": {"terms": {"Key": {"state": "propuesta", "kind": "Objeto"}}, "people": {"Mira": {"gender": "mujer", "state": "propuesta"}}}}
    before = json.dumps(vocab)
    rows = bible.rows_of("2", bible.NOW, vocab, [_fact("vuela", state="propuesta", fragment="空は飛んだ")])
    key, mira, fact = (next(r for r in rows if r["subject"] == s) for s in ("Key", "Mira", "空"))
    assert (key["kind"], key["fact"], mira["fact"], fact["fragment"]) == ("Objeto", "Llave", "mujer; seria", "空は飛んだ")
    assert [r["subject"] for r in bible.find(rows, "OBJETO llave")] == ["Key"] == [r["subject"] for r in bible.find(rows, state="propuesta", kind="Objeto")]
    yes, _ = bible.decide(vocab, [], key, True)
    assert yes["tr_cards"]["terms"]["Key"] == {"kind": "Objeto"} and yes["tr_glossary"] == vocab["tr_glossary"]
    no, _ = bible.decide(vocab, [], mira, False)
    assert no["tr_notes"] == "Tono ligero\nRook: ladrón" and "people" not in no["tr_cards"]
    _, facts = bible.decide(vocab, [_fact("vuela", state="propuesta")], fact, False)
    assert facts[0]["state"] == "rechazada" and not facts[0]["share"]
    new = bible.put_card(vocab, bible.TERM, "Old Key", "Llave vieja", {"aliases": "Key"}, "Key")
    assert new["tr_glossary"][1] == ["Old Key", "Llave vieja"] and list(new["tr_cards"]["terms"]) == ["Old Key"]
    assert bible.put_card(vocab, bible.PERSON, "Mira", "alegre", {}, "Mira")["tr_notes"].splitlines()[1] == "Mira: alegre"
    assert json.dumps(vocab) == before  # cancelar no deja nada cambiado


def test_bible_export_leaves_private_facts_out():
    rows = bible.rows_of("2", bible.NOW, {"tr_glossary": [["Gate", "=Puerta"]]}, [_fact("vuela", fragment="空は飛んだ"), _fact("SECRETO", share=False)])
    for ext in (".md", ".csv", ".json"):
        out = Path(TMP) / f"biblia{ext}"
        assert bible.export(rows, out, "Serie") == 2
        text = out.read_text(encoding="utf-8-sig")
        assert "空は飛んだ" in text and "SECRETO" not in text, ext
    with open(Path(TMP) / "biblia.csv", encoding="utf-8-sig", newline="") as f:
        assert [r["Hecho o traducción"] for r in csv.DictReader(f)] == ["'=Puerta", "vuela"]  # Excel no la ejecuta
    assert bible.export(rows, out, "Serie", private=True) == 3 and "SECRETO" in out.read_text(encoding="utf-8")


def test_bible_window_confirms_and_saves():
    from PySide6.QtWidgets import QDialog, QPushButton, QTreeWidget
    from lnc.sesion.review import restore
    from lnc.ventana import bible_panel
    from tests.helpers import make_novel, visible_window
    root, app = visible_window()
    try:
        app.pdf = make_novel()
        app.show_book(convert.analyze(app.pdf))
        fragment = convert.body_text(next(b for b in app.book.blocks if b.kind == "p" and len(b.html) > 30))[3:30]
        app.timeline = [_fact("propuesto", "Lía", state="propuesta", fragment=fragment)]
        app.tr_glossary, app.tr_notes = [["Gate", "Puerta"]], "Lía: maga"

        def press(win):
            def button(win, text):
                return next(b for b in win.findChildren(QPushButton) if b.text() == text)
            tree = win.findChild(QTreeWidget)
            assert tree.topLevelItemCount() == 3
            tree.setCurrentItem(tree.topLevelItem(2))
            button(win, "Confirmar").click()
            tree.setCurrentItem(tree.topLevelItem(0))
            assert not button(win, "Confirmar").isEnabled()
            button(win, "Quitar").click()
            return 1
        with patch.object(QDialog, "exec", press):
            bible_panel.show(app)
        assert "state" not in app.timeline[0] and app.tr_notes == "" and app.tr_glossary == [["Gate", "Puerta"]]
        saved = restore(app.pdf, convert.analyze(app.pdf)).state
        assert saved["timeline"] == app.timeline
        k = bible_panel.find_block(app, fragment)
        assert fragment in convert.body_text(app.book.blocks[k])
        editor = app.open_block(k)
        assert editor.goto_mark(k)
        with patch.object(bible_panel, "fact_dialog", side_effect=lambda app, parent, old: _fact("nuevo", **old | {"subject": "Lía"})):
            editor.add_fact(fragment)
        assert app.timeline[1]["fragment"] == fragment and app.timeline[1]["chapter"]
    finally:
        app.close()
