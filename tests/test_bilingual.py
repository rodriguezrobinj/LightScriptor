"""Editor bilingüe: qué párrafo va con cuál, las señales, el intercambio XLIFF y la vuelta al libro."""
from pathlib import Path
from unittest.mock import patch

from lnc.motor import bilingual as bi, convert
from lnc.motor.bilingual.align import chapter_number
from lnc.motor.bilingual.signals import trust

TMP = None

EN = [("Chapter 1: The Tower", True), ("The keeper climbed the 41 steps without lighting the lamp.", False), ("“Who is there?” asked a voice.", False),
      ("...", False), ("Nobody answered. There was only the wind, pushing the shutters and bringing the smell of salt from the harbour.", False),
      ("...", False), ("He went down again, and he did not sleep.", False),
      ("Chapter 2: The Letter", True), ("The letter arrived in 1874.", False), ("...", False), ("She read it twice, folded it and burned it.", False),
      ("Chapter 3: The Sea", True), ("The sea was calm that morning.", False), ("Rem looked at the boats and said nothing at all to her sister.", False)]
ES = [("Capítulo 1: La torre", True), ("El guardián subió los 41 peldaños sin encender el farol.", False), ("—¿Quién anda ahí? —preguntó una voz.", False),
      ("...", False), ("Nadie contestó.", False), ("Solo estaba el viento, que empujaba las contraventanas y traía del puerto un olor a sal.", False),
      ("...", False), ("Volvió a bajar y no durmió.", False),
      ("Capítulo 3: El mar", True), ("El mar estaba en calma aquella mañana.", False), ("Rem miró los barcos", False), ("y no le dijo nada a su hermana.", False),
      ("Nota del traductor: gracias por leer hasta aquí; el próximo tomo sale en otoño y, como siempre, los errores que haya son míos y de nadie más.", False)]


def _side(rows, lang, name):
    chapter, out = "", []
    for n, (text, heading) in enumerate(rows):
        chapter = text if heading else chapter
        out.append(bi.Segment(text, n, heading, chapter))
    return {"path": name, "sha": "x", "lang": lang, "title": "T", "segments": out}


def _project():
    return bi.Project.build(_side(EN, "en", "a.pdf"), _side(ES, "es", "b.pdf"))


def test_bilingual_alignment_survives_missing_split_and_repeated():
    made = [(a, b) for a, b, _ in bi.align(EN, ES)]
    assert made[:7] == [((0,), (0,)), ((1,), (1,)), ((2,), (2,)), ((3,), (3,)), ((4,), (4, 5)), ((5,), (6,)), ((6,), (7,))], made
    assert made[7:11] == [((n,), ()) for n in (7, 8, 9, 10)]  # el capítulo 2 no está: no se empareja con el 3
    assert made[11:] == [((11,), (8,)), ((12,), (9,)), ((13,), (10, 11)), ((), (12,))], made
    back = [(b, a) for b, a, _ in bi.align(ES, EN)]
    assert ((4, 5), (4,)) in back and sum(not a for _, a in back) == 1  # varios a uno
    assert [chapter_number(t) for t in ("第十二章", "第三話", "Capítulo 7", "Prólogo")] == [12, 3, 7, None]
    ja = [("第一章", True), ("空は笑った。", False), ("「行くぞ」", False), ("第二章", True), ("雨だった。", False)]
    es = [("Capítulo 1", True), ("Sora sonrió.", False), ("—¡Vamos!", False), ("Capítulo 2", True), ("Llovía.", False)]
    assert [(a, b) for a, b, _ in bi.align(ja, es, [("空", "Sora")])] == [((n,), (n,)) for n in range(5)]
    assert bi.align([], ES[:1]) == [((), (0,), 0)]


def test_bilingual_signals_explain_themselves():
    def kinds(a, b, **more):
        return [k for k, _ in bi.signals(a, b, "en", "es", **more)]
    assert kinds("The keeper climbed the stairs.", "El guardián subió las escaleras.") == []
    assert kinds("He did not sleep.", "Durmió.") == ["Negación"] and kinds("He slept.", "No durmió.") == ["Negación"]
    assert kinds("There were 41 ships.", "Había 14 barcos.") == ["Cifras"]
    assert kinds("Is he here?", "Está aquí.") == ["Sentido"]
    assert kinds("Hello.", "") == ["Omisión"] and kinds("", "Hola.") == ["Añadido"]
    assert kinds("Lyra looked at the sea.", "Miró el mar.", names=[("Lyra", "Lira")]) == ["Nombres"]
    assert kinds("Lyra looked at the sea.", "Lira miró el mar.", names=[("Lyra", "Lira")]) == []
    assert "Tratamiento" in kinds("Thanks, Rem.", "Gracias, Rem-san.")
    assert [k for k, _ in bi.signals("彼は来なかった。", "Vino.", "ja", "es")] == ["Negación"]
    sure, why = trust(.9, bi.signals("He did not sleep.", "Durmió.", "en", "es"))
    assert sure == .65 and "niega" in why[0]


def test_bilingual_pairs_can_be_fixed_by_hand():
    p = _project()
    total = [sorted(n for pair in p.pairs for n in side(pair)) for side in (lambda x: x.a, lambda x: x.b)]
    n = next(n for n, x in enumerate(p.pairs) if len(x.b) == 2)
    p.split(n, 1, 1)
    assert (p.pairs[n].text, p.pairs[n + 1].a) == ("Nadie contestó.", []) and p.pairs[n + 1].text.startswith("Solo estaba")
    p.join(n)
    assert len(p.pairs[n].b) == 2
    p.shift(n)
    assert len(p.pairs[n].b) == 1 and p.pairs[n + 1].text.split(bi.PARA)[0].startswith("Solo estaba")
    p.shift(n, down=False)
    assert len(p.pairs[n].b) == 2
    p.put(n, "Nadie respondió.\nSolo el viento.")
    assert p.pairs[n].state == bi.REVIEWED and "Nadie contestó." in p.pairs[n].history[0][0]
    p.mark(n, bi.LOCKED)
    for change in (lambda: p.put(n, "x"), lambda: p.join(n), lambda: p.split(n), lambda: p.shift(n - 1, down=False)):
        try:
            change()
            raise AssertionError("una pareja bloqueada no se toca")
        except ValueError:
            pass
    assert total == [sorted(k for pair in p.pairs for k in side(pair)) for side in (lambda x: x.a, lambda x: x.b)]  # nada se pierde
    lost = next(k for k, x in enumerate(p.pairs) if not x.b and x.a)
    p.put(lost, "Capítulo 2: La carta")
    texts, extra, problems = p.changes()
    assert texts == {4: "Nadie respondió.", 5: "Solo el viento."} and extra == [(7, "Capítulo 2: La carta")] and not problems
    path = Path(TMP) / "p.json"
    p.save(path)
    again = bi.Project.load(path)
    assert again.to_dict() == p.to_dict()
    path.write_text(path.read_text("utf-8").replace('"a": [\n    1\n   ]', '"a": [\n    0\n   ]'), "utf-8")
    try:
        bi.Project.load(path)
        raise AssertionError("dos parejas con el mismo párrafo")
    except ValueError as e:
        assert "dañado" in str(e)


def test_bilingual_xliff_comes_back_whole():
    p = _project()
    p.put(1, "El <i>guardián</i> & los 41 <b>peldaños <i>altos</i></b> ⟦0⟧ <a href=\"x\">fin</a>.")
    p.mark(1, bi.APPROVED)
    p.mark(2, bi.LOCKED)
    p.mark(4, bi.REVIEWED)
    p.offer(3, "…", "DeepL")
    before, one, two = p.to_dict(), Path(TMP) / "uno.xlf", Path(TMP) / "dos.xlf"
    bi.write_xliff(p, one)
    count = bi.read_xliff(p, one)
    assert count == {"changed": 0, "same": len(p.pairs), "locked": 0, "unknown": 0, "different": 0}, count
    assert p.to_dict() == before
    bi.write_xliff(p, two)
    assert one.read_bytes() == two.read_bytes()
    # otro programa cambia una traducción, toca una bloqueada, un original y añade una suya
    text = one.read_text("utf-8")
    ids = [x.id for x in p.pairs]
    text = text.replace("Volvió a bajar y no durmió.", "Bajó y no pegó ojo.").replace("¿Quién anda ahí?", "¿Quién es?")
    text = text.replace("The sea was calm that morning.", "The sea was angry.").replace(f'id="{ids[0]}"', 'id="otro"')
    two.write_text(text, "utf-8")
    count = bi.read_xliff(p, two)
    assert (count["changed"], count["locked"], count["different"], count["unknown"]) == (1, 1, 1, 1), count
    n = next(n for n, x in enumerate(p.pairs) if x.text == "Bajó y no pegó ojo.")
    assert p.pairs[n].origin == "XLIFF" and p.pairs[2].text.startswith("—¿Quién anda")
    for bad in ('<!DOCTYPE x [<!ENTITY a "b">]><xliff/>', "<xliff", '<xliff xmlns="urn:oasis:names:tc:xliff:document:2.0" version="2.0"/>'):
        two.write_text(bad, "utf-8")
        try:
            bi.read_xliff(p, two)
            raise AssertionError(bad)
        except ValueError:
            pass


def test_bilingual_memory_says_where_it_comes_from():
    memory = bi.Memory()
    memory.add("The keeper climbed the forty steps of the tower.", "El guardián subió los cuarenta peldaños de la torre.", "tomo 1")
    memory.add("The keeper climbed the forty steps of the tower.", "Subió los cuarenta peldaños.", "TMX")
    assert [(o, r) for _, o, r in memory.look("The keeper climbed the  forty steps of the tower.")] == [("tomo 1", 1.0), ("TMX", 1.0)]
    near = memory.look("The keeper climbed the fifty steps of the tower.")
    assert near and near[0][1] == "tomo 1" and .8 < near[0][2] < 1 and memory.look("Nothing like it in the whole wide world today.") == []


def _books():
    """Dos libros de texto: el original, en inglés, y su traducción con un párrafo de menos y dos partidos."""
    source, target = Path(TMP) / "tower.md", Path(TMP) / "torre.md"
    lines = ["# Chapter 1", "The keeper climbed the 41 steps without lighting the lamp.", "Who is there? asked a voice from the dark end of the hall.",
             "Nobody answered. The wind pushed the shutters all night long, the rain came in under the door, and the old clock of the "
             "hall, which had not struck a single hour since the war, struck three times while the keeper held his breath.", "He went down again and *did not* sleep.",
             "# Chapter 2", "The letter arrived in the winter of 1874 with the seal broken.", "She read it twice, folded it and burned it."]
    said = ["# Capítulo 1", "El guardián subió los 14 peldaños sin encender el farol.", "¿Quién anda ahí?", "preguntó una voz desde el fondo oscuro de la sala.",
            "Volvió a bajar y *no* durmió.", "# Capítulo 2", "La carta llegó en el invierno de 1874 con el sello roto.", "La leyó dos veces, la dobló y la quemó."]
    source.write_text("\n\n".join(lines), "utf-8")
    target.write_text("\n\n".join(said), "utf-8")
    return source, target


def test_bilingual_window_edits_reach_the_book_and_come_back():
    from lnc.ventana import bilingual as window
    from tests.helpers import visible_window, wait_for
    source, target = _books()
    root, app = visible_window()
    book = convert.analyze(target)
    app.pdf = target
    app.show_book(book)
    app.lang_var.set("es")
    app.tr_glossary = [["keeper", "guardián"]]
    made = window._build(str(source), str(target), [("keeper", "guardián")], bi.side_of(book, target))
    kept = target.with_name("torre.md.lnepub.bilingue.json")
    ed = window.Editor(app, made, kept)
    pairs = lambda: [(len(p.a), len(p.b)) for p in ed.project.pairs]  # noqa: E731
    assert pairs() == [(1, 1), (1, 1), (1, 2), (1, 0), (1, 1), (1, 1), (1, 1), (1, 1)], pairs()
    ed.filter.setCurrentText("Aviso: cifras")
    ed.refresh()
    assert ed.model.rows == [1] and "Cifras" in ed.why.text()
    ed.text.setPlainText("El guardián subió los 41 peldaños sin encender el farol.")
    ed.mark(bi.APPROVED)
    assert ed.model.rows == [] and ed.project.pairs[1].state == bi.APPROVED
    ed.filter.setCurrentText(window.MISSING)
    ed.refresh()
    assert ed.model.rows == [3]
    # lo que propone un motor entra como alternativa, con su origen, y no toca el texto
    with patch("lnc.motor.translate.attempt", lambda name, texts, *a, **k: ([f"{name}: {t[:6]}" for t in texts], {})):
        ed.send([3], [("DeepL", "k", "", ""), ("Claude", "k", "m", "")], False)
        assert wait_for(lambda: not ed.asking)
    offered = {ed.options.item(n).data(window.ROLE) for n in range(ed.options.count())}
    assert offered == {("DeepL: Nobody", "DeepL"), ("Claude: Nobody", "Claude · m")} and not ed.project.pairs[3].text, offered
    ed.text.setPlainText("Nadie contestó, y el viento empujó las contraventanas toda la noche.")
    ed.filter.setCurrentText(window.ALL)
    ed.refresh()
    ed.pick(4)
    ed.lock()
    ed.text.setPlainText("x")
    ed.join()
    assert ed.project.pairs[4].text == "Volvió a bajar y <i>no</i> durmió." and len(ed.project.pairs) == 8
    ed.pick(6)
    ed.join()
    assert len(ed.project.pairs) == 7
    ed.undo()
    assert len(ed.project.pairs) == 8
    ed.apply()
    texts = [convert._plain(b) for b in app.book.blocks if b.kind in ("p", "heading")]
    assert texts[1] == "El guardián subió los 41 peldaños sin encender el farol." and len(texts) == 9, texts
    assert texts[4].startswith("Nadie contestó, y el viento") and texts[5] == "Volvió a bajar y no durmió."
    assert ed.project.changes() == ({}, [], []) and ed.project.pairs[1].state == bi.APPROVED
    ed.win.close()
    # el libro cambia fuera del editor bilingüe: al volver, las parejas siguen a sus párrafos
    k = next(k for k, b in enumerate(app.book.blocks) if "Nadie" in convert._plain(b))
    app.apply_edits([[k, k + 1, "Nadie contestó."]], None)
    app.apply_edits([[1, 2, "Un párrafo nuevo.\n\n" + convert.section_text(app.book, 1, 2)]], None)
    ed = window.choose(app)
    found = {p.a[0]: p.text for p in ed.project.pairs if p.a}
    assert found[3] == "Nadie contestó." and found[1].startswith("El guardián subió los 41") and ed.project.changes() == ({}, [], [])
    assert [p.text for p in ed.project.pairs if not p.a] == ["Un párrafo nuevo."] and ed.project.pairs[2].state == bi.APPROVED
    ed.win.close()
    app.close()
