"""Gramática avanzada: reglas propias, excepciones, caché por servidor y revisión al escribir."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from lnc.motor import convert, grammar, grammar_rules

TMP = None


def test_intensive_choices_preserve_markup():
    text = "Ella fué."
    with patch.object(grammar, "_post", return_value={"matches": []}) as post:
        grammar.check([text], "local", "es", picky=True)
        assert post.call_args.args[1]["level"] == "picky"
    matches = {grammar.key(text): [[5, 3, "Tilde", ["fue", "iba"], "TILDE", "GRAMMAR"]]}
    rows = grammar.issues([convert.Block("p", 1, "Ella <i>fué</i>.")], matches, variants=True)
    assert rows[0][2]["iba"][2] == "Ella <i>iba</i>."


def test_grammar_rules_exceptions_and_context():
    rules = grammar_rules.Rules(
        [{"find": "ropaje", "replace": "ropa"}, {"find": r"(\d+) años de edad", "replace": r"\1 años", "regex": True, "where": "narración"},
         {"rule": "ESTILO", "where": "diálogos"}, {"find": "(a+)+b", "regex": True}, {"find": "[", "regex": True}, "mal"], names=["Lía Sol"])
    assert len(rules.own) == 2  # las que no acabarían nunca o no son válidas no entran
    row = [0, 3, "Tilde.", ["Lia"], "TILDE", "GRAMMAR"]
    assert rules.apply("Lía llegó.", [row]) == [] and rules.apply("Vía llegó.", [row]) == [row]
    style = [2, 4, "Suena raro.", [], "ESTILO", "STYLE"]
    assert rules.apply("—Pues vale.", [style]) == [] and rules.apply("Dijo pues vale.", [style]) == [style]
    blocks = [convert.Block("p", 1, "Su <i>Ropaje</i> nuevo.[[n:ver tomo 1]]"), convert.Block("p", 1, "Tenía 20 años de edad."),
              convert.Block("p", 1, "—Tenía 20 años de edad."),
              convert.Block("p", 2, "—¿Usted lo sabe? Tú tienes la llave."), convert.Block("p", 2, "Nadie abrió la puerta. Nadie abrió la puerta.")]
    found = {grammar.key(convert._plain(b).strip()): [] for b in blocks[3:]}
    made = grammar.issues(blocks, found, variants=True, rules=rules)
    assert [(i.block, list(options)) for i, _, options in made] == [(0, ["Ropa"]), (1, ["20 años"]), (3, []), (4, [])], made
    assert "<i>Ropa</i>" in made[0][2]["Ropa"][2]


def test_grammar_alternatives_keep_notes_and_unicode():
    """Un fallo tras una nota al pie y un emoji se arregla sin llevarse la nota ni el marcado, y deshacer devuelve lo mismo."""
    from tests.helpers import editor_book, visible_window
    root, window = visible_window()
    try:
        editor_book(window)
        k = next(n for n, b in enumerate(window.book.blocks) if b.kind == "p")
        block = window.book.blocks[k]
        block.html = 'Ya 😀 vino<span class="nota">Un <i>saludo</i>.</span> y <b>ella fué</b> feliz.'
        text = convert._plain(block).strip()
        at = text.index("fué")
        rows = grammar.issues(window.book.blocks, {grammar.key(text): [[at, 3, "Tilde", ["fue", "iba"], "T", "GRAMMAR"]]}, variants=True)
        assert list(rows[0][2]) == ["fue", "iba"]
        before = block.html
        window.apply_fixes([rows[0][2]["iba"]], "")
        assert window.book.blocks[k].html == before.replace("fué", "iba") and "😀" in before and "saludo" in before
        window.undo()
        assert window.book.blocks[k].html == before
    finally:
        window.close()


def test_grammar_cache_keeps_each_language_and_server():
    path = Path(TMP) / "gramatica.json"
    row = [[0, 2, "m", [], "R", "GRAMMAR"]]
    grammar.merge(path, "es", "local", {"a": row})
    grammar.merge(path, "es", "public", {"b": row})
    grammar.merge(path, "en", "local", {"c": row})
    assert grammar.load(path, "es", "local") == {"a": row} and grammar.load(path, "es", "public") == {"b": row}
    assert grammar.load(path, "en", "local") == {"c": row} and grammar.load(path, "en", "public") == {}
    assert json.loads(path.read_text(encoding="utf-8"))["lang"] == "en"  # lo último, donde lo leen las versiones de antes


class _Server:
    """Un LanguageTool de mentira en este equipo: marca «fué» y tarda lo que diga hold."""

    def __enter__(self):
        self.asked, self.hold = [], threading.Event()
        self.hold.set()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                text = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())["text"][0]
                outer.asked.append(text)
                outer.hold.wait(10)
                found = [{"offset": len(text[:n].encode("utf-16-le")) // 2, "length": 3, "message": "Sobra la tilde.",
                          "replacements": [{"value": "fue"}, {"value": "iba"}], "rule": {"id": "T", "category": {"id": "GRAMMAR"}}}
                         for n in range(len(text)) if text.startswith("fué", n)]
                body = json.dumps({"matches": found}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # se cortó la petición, como debe

            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        return self

    def __exit__(self, *_):
        self.hold.set()
        self.server.shutdown()
        self.server.server_close()


def test_live_grammar_marks_only_the_text_it_checked():
    from PySide6.QtGui import QTextCursor
    from lnc.motor import grammar_live
    from tests.helpers import editor_book, visible_window, wait_for
    root, window = visible_window()
    try:
        with _Server() as server, patch.dict(grammar_live.WAIT, custom=30):
            window.settings["grammar"] = {"engine": "custom", "url": server.url}
            window.settings["grammar_live"] = True
            editor_book(window)
            ed = window.edit_text()
            sheet = ed.sheet
            block = next(b for b in iter_blocks(sheet.document()) if b.text().startswith("Uno del"))
            number, before = block.blockNumber(), block.text()

            def write(text):
                cursor = QTextCursor(sheet.document().findBlockByNumber(number))
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                cursor.insertText(text)
                sheet.setTextCursor(cursor)

            def live():
                return ed.live_issues(sheet.document().findBlockByNumber(number))
            write(" 😀 Ella fué.")
            assert wait_for(lambda: live())
            [issue] = live()
            assert issue.options == ("fue", "iba")
            server.hold.clear()  # la respuesta a esto llega cuando el párrafo ya dice otra cosa
            write(" Y fué")
            asked = len(server.asked)
            assert wait_for(lambda: len(server.asked) > asked)
            write(" lejos")
            assert live() == []  # ni las marcas de antes ni las que vengan tarde
            assert not ed.fix_live(issue)
            server.hold.set()
            assert wait_for(lambda: len(live()) == 2)
            assert ed.fix_live(live()[0], "iba")
            now = sheet.document().findBlockByNumber(number).text()
            assert now == before + " 😀 Ella iba. Y fué lejos"
            sheet.undo()
            assert sheet.document().findBlockByNumber(number).text() == before + " 😀 Ella fué. Y fué lejos"
            window.settings["grammar"] = {"engine": "public"}  # otro servidor, de fuera: no se manda sin permiso
            assert not ed.live_on()
            ed.win.done(0)  # es modal: abierto, las pruebas siguientes de este proceso no podían preguntar nada
    finally:
        window.close()


def iter_blocks(doc):
    block = doc.firstBlock()
    while block.isValid():
        yield block
        block = block.next()
