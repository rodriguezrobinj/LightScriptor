import json
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path
import pymupdf
from lnc.motor import convert

from tests.helpers import editor_book, make_novel, time_ns, visible_window, wait_for

TMP = None


def _fake_lt(answer):
    """Servidor LanguageTool falso en un hilo: answer(campos del POST) -> (código, cabeceras, JSON). Devuelve
    (dirección, posts recibidos, servidor); server.shutdown() lo para."""
    import http.server
    import threading
    import urllib.parse

    posts = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"[]")

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
            fields = {k: v[0] for k, v in urllib.parse.parse_qs(body).items()}
            posts.append(fields)
            code, headers, reply = answer(fields)
            self.send_response(code)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode("utf-8"))

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}", posts, server


def _lt_match(text, wrong, replacement, category="GRAMMAR", rule="AGREEMENT"):
    """Un fallo como los de LanguageTool 6.6, con su posición en UTF-16 (Java) dentro de text."""
    offset = len(text[:text.index(wrong)].encode("utf-16-le")) // 2
    return {"message": f"Mal: {wrong}", "offset": offset, "length": len(wrong.encode("utf-16-le")) // 2,
            "replacements": [{"value": replacement}], "rule": {"id": rule, "category": {"id": category}}}


def test_grammar_check_maps_matches_to_their_paragraph():
    """Los párrafos van juntos en una petición; cada fallo vuelve a su párrafo en sus letras, también tras un emoji
    (Java cuenta en UTF-16); el que cruza dos párrafos se descarta; las reglas apagadas y la clave van en el POST;
    un 429 se reintenta."""
    from lnc.motor import grammar

    texts = ["Hola 😀 ellos fue.", "Me dijo que habia que irse."]
    joined = "\n\n".join(texts)
    calls = []

    def answer(fields):
        calls.append(1)
        if len(calls) == 1:
            return 429, {"Retry-After": "0"}, {}
        cross = {"message": "x", "offset": len(texts[0].encode("utf-16-le")) // 2 - 2, "length": 6,  # «.», ¶ y «Me»
                 "replacements": [], "rule": {"id": "X", "category": {"id": "GRAMMAR"}}}
        return 200, {}, {"matches": [_lt_match(fields["text"], "fue", "fueron"),
                                     _lt_match(fields["text"], "habia", "había", "TYPOS"), cross]}

    base, posts, server = _fake_lt(answer)
    try:
        found = grammar.check(texts, base, "es", "yo", "clave")
    finally:
        server.shutdown()
    assert [texts[0][a:a + n] for a, n, *_ in found[0]] == ["fue"], found
    assert [texts[1][a:a + n] for a, n, *_ in found[1]] == ["habia"], found
    assert found[0][0][2:] == ["Mal: fue", ["fueron"], "AGREEMENT", "GRAMMAR"], found
    assert len(posts) == 2 and posts[1]["text"] == joined and posts[1]["language"] == "es", posts
    assert "MORFOLOGIK_RULE_ES" in posts[1]["disabledRules"], posts[1]
    assert posts[1]["username"] == "yo" and posts[1]["apiKey"] == "clave", posts[1]
    assert grammar.batches(["a" * 10] * 5, 25) == [(0, 2), (2, 4), (4, 5)]


def test_grammar_check_refused_key_says_so():
    from lnc.motor import grammar

    base, _, server = _fake_lt(lambda fields: (401, {}, {}))
    try:
        grammar.check(["Hola."], base, "es")
        message = ""
    except grammar.GrammarError as e:
        message = str(e)
    finally:
        server.shutdown()
    assert "clave" in message, message


def test_grammar_issues_fix_only_when_safe():
    """El arreglo cambia solo el fragmento marcado si no cruza etiquetas; si no, el aviso es a mano. Las
    sugerencias de puntuación son «Estilo y puntuación» (Menor). Un párrafo editado ya no tiene sus avisos."""
    from lnc.motor import grammar

    blocks = [convert.Block("p", 3, "Ellos fue a la casa."), convert.Block("p", 4, "el llegó y vio el <i>jardín</i>"),
              convert.Block("p", 5, "Es <i>tu</i> casa hoy."),convert.Block("p", 6, "Lo siento pero no."),
              convert.Block("p", 7, "&lt;Estado&gt; Ellos<br/>fue a la casa.")]  # «<Estado>» es texto, no una etiqueta
    texts = [convert._plain(b).strip() for b in blocks]
    found = {grammar.key(texts[0]): [[6, 3, "Concordancia.", ["fueron"], "AGREEMENT", "GRAMMAR"]],
             grammar.key(texts[1]): [[0, 2, "Tilde.", ["él"], "EL_TILDE", "GRAMMAR"]],
             grammar.key(texts[2]): [[3, 7, "Tilde.", ["tú casa"], "TU", "GRAMMAR"]],
             grammar.key(texts[3]): [[9, 5, "Coma.", [", pero", " pero,"], "COMMA_PERO", "PUNCTUATION"]],
             grammar.key(texts[4]): [[15, 3, "Concordancia.", ["fueron"], "AGREEMENT", "GRAMMAR"]]}
    issues = grammar.issues(blocks, found)
    assert [(i.kind, i.level, i.block) for i in issues] == [
        ("grammar", "Revisar", 0), ("grammar", "Revisar", 1), ("grammar", "Revisar", 2),
        ("grammar-style", "Menor", 3), ("grammar", "Revisar", 4)], issues
    first = issues[0]
    assert first.edit == (0, 1, "Ellos fueron a la casa.") and first.title == "Gramática: «fue»", first
    assert convert._issue_span(first, blocks) == (6, 9), convert._issue_span(first, blocks)
    assert issues[1].edit == (1, 2, "él llegó y vio el <i>jardín</i>"), issues[1]
    assert issues[2].edit is None, issues[2]  # cruza la cursiva
    assert issues[3].edit == (3, 4, "Lo siento, pero no.") and "« pero,»" in issues[3].solution, issues[3]
    assert issues[4].edit == (4, 5, "<Estado> Ellos<br/>fueron a la casa."), issues[4]
    assert convert._issue_span(issues[4], blocks) == (15, 18), convert._issue_span(issues[4], blocks)
    literal = [convert.Block("p", 8, "Pulsa &lt;smal&gt; y ya.")]  # «<small>» sería una etiqueta: se perdía
    [typo] = grammar.issues(literal, {grammar.key("Pulsa <smal> y ya."): [[7, 4, "Falta.", ["small"], "X", "TYPOS"]]})
    assert typo.edit is None, typo
    edited = [convert.Block("p", 3, "Ellos fueron a la casa.")] + blocks[1:4]
    assert [i.block for i in grammar.issues(edited, found) if i.kind == "grammar"] == [1, 2]


def test_grammar_review_saves_each_batch_and_resumes():
    """review manda solo lo que la caché no tiene y la guarda lote a lote: si el segundo lote falla, el primero ya
    está guardado y no se vuelve a mandar. Una caché de otras reglas u otro idioma no vale."""
    import io
    from unittest.mock import patch
    from lnc.motor import grammar

    texts = ["a" * 30, "b" * 30, "c" * 30]
    fail = [False]

    posts = []

    def answer(request, timeout):
        text = grammar.urllib.parse.parse_qs(request.data.decode())["text"][0]
        posts.append(text)
        if fail[0] and text.startswith("b"):
            raise grammar.urllib.error.HTTPError(request.full_url, 401, "", {}, None)
        return io.BytesIO(json.dumps({"matches": [_lt_match(text, text[:2], "x")]}).encode())

    base = "https://example.invalid"
    path = TMP / "libro.lnepub.gramatica.json"
    with patch.object(grammar.urllib.request, "urlopen", side_effect=answer):
        fail[0] = True
        try:
            grammar.review(path, base, texts, "es", limit=40)
        except grammar.GrammarError:
            pass
        kept = grammar.load(path, "es")
        fail[0] = False
        done = grammar.review(path, base, texts, "es", limit=40)
        again = grammar.review(path, base, texts, "es", limit=40)
    assert list(kept) == [grammar.key(texts[0])], kept
    assert done == (2, 2, 0, 2, 0) and again == (0, 0, 0, 0, 0), (done, again)
    assert [text[0] for text in posts] == ["a", "b", "b", "c"], posts
    assert len(grammar.load(path, "es")) == 3 and grammar.load(path, "en") == {}
    data = json.loads(path.read_text(encoding="utf-8"))
    data["rules"] = "otra"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert grammar.load(path, "es") == {}


def test_grammar_fix_maps_visible_text():
    from lnc.motor import grammar

    blocks = [convert.Block("p", 1, "El er<i>ror</i> persiste.", opening='<p id="error">'),
              convert.Block("p", 1, "El <i>error</i> persiste.", opening='<p id="error">')]
    found = {grammar.key("El error persiste."): [[3, 5, "Revisa la palabra.", ["fallo"], "TEST", "GRAMMAR"]]}
    manual, automatic = grammar.issues(blocks, found)
    assert manual.edit is None and "Editar texto" in manual.solution, manual
    assert automatic.edit == (1, 2, '<p id="error">El <i>fallo</i> persiste.'), automatic


def test_grammar_review_counts_oversize_paragraphs():
    from unittest.mock import patch
    from lnc.motor import grammar

    path = TMP / "limite.gramatica.json"
    too_long = "a" * 41
    with patch.object(grammar, "_post", return_value={"matches": []}) as post:
        result = grammar.review(path, "fake", ["Primero.", too_long, "😀" * 21, "Último."], "es", limit=40)
    assert result == (2, 0, 2, 0, 0), result
    assert [call.args[1]["text"] for call in post.call_args_list] == ["Primero.\n\nÚltimo."]
    assert grammar.load(path, "es") == {grammar.key(text): [] for text in ("Primero.", "Último.")}


def test_grammar_incomplete_answers_are_not_a_clean_review():
    """Una respuesta sin resultados válidos se guardaba como «revisado y limpio»: el párrafo no se volvía a consultar
    nunca. Ahora el lote queda pendiente, con lo ya revisado intacto."""
    import http.client
    from unittest.mock import patch
    from lnc.motor import grammar

    path = TMP / "incompleta.gramatica.json"
    text = "a😀b fue"
    match = _lt_match(text, "fue", "fueron")
    with patch.object(grammar, "_post", return_value={"matches": []}) as post:
        assert grammar.review(path, "fake", ["Limpio."], "es")[:3] == (1, 0, 0)
        assert grammar.review(path, "fake", ["Limpio."], "es")[:3] == (0, 0, 0) and post.call_count == 1
    bad = [{}, {"matches": None}, [], "error", {"matches": ["x"]}, {"matches": {}}]
    bad += [{"matches": [match | change]} for change in (
        {"offset": -1}, {"offset": 999}, {"length": 999}, {"offset": "0"}, {"length": True}, {"offset": 2, "length": 1},
        {"message": None}, {"replacements": "MAL"}, {"replacements": [{"value": 3}]}, {"rule": "MAL"})]
    for reply in bad:
        with patch.object(grammar, "_post", return_value=reply):
            try:
                grammar.review(path, "fake", [text], "es")
                raise AssertionError(f"aceptada: {reply}")
            except grammar.GrammarError as e:
                assert "incompleta" in str(e), e
        assert grammar.load(path, "es") == {grammar.key("Limpio."): []}, reply
    cut = http.client.IncompleteRead(b'{"matches": [')
    with patch.object(grammar.urllib.request, "urlopen", side_effect=cut):
        try:
            grammar.review(path, "https://example.invalid", [text], "es")
            raise AssertionError("respuesta cortada aceptada")
        except grammar.GrammarError:
            pass
    with patch.object(grammar, "_post", return_value={"matches": [match]}):
        assert grammar.review(path, "fake", [text], "es")[:3] == (1, 1, 0)
    assert grammar.load(path, "es")[grammar.key(text)][0][:2] == [4, 3]


def test_grammar_answer_that_ran_out_of_time_is_split_and_the_rest_stays_pending():
    """LanguageTool avisa con incompleteResults de que cortó la revisión por tiempo: se repite por mitades, y solo el
    párrafo que ni solo acaba queda pendiente."""
    from unittest.mock import patch
    from lnc.motor import grammar

    path = TMP / "a medias.gramatica.json"
    texts = ["Uno.", "Dos eterno.", "Tres."]

    def answer(base, fields):
        return {"matches": [], "warnings": {"incompleteResults": "eterno" in fields["text"]}}

    with patch.object(grammar, "_post", side_effect=answer):
        done = grammar.review(path, "fake", texts, "es")
    assert (done.checked, done.pending, done.skipped) == (2, 1, 0), done
    assert set(grammar.load(path, "es")) == {grammar.key("Uno."), grammar.key("Tres.")}


def test_grammar_cache_belongs_to_a_server():
    """Lo revisado con un servidor no vale para otro con otras reglas; el local cambia de puerto y sigue siendo el
    mismo. De una caché de antes solo se conservan los avisos: un «limpio» pudo salir de una respuesta incompleta."""
    from unittest.mock import patch
    from lnc.motor import grammar

    path = TMP / "perfil.gramatica.json"
    local, mine = grammar.profile("local", "http://127.0.0.1:5001"), grammar.profile("custom", "http://yo:clave@lt.example/")
    assert local == grammar.profile("local", "http://127.0.0.1:6002") != mine
    assert mine == grammar.profile("custom", "http://yo:clave@LT.example") != grammar.profile("custom", "http://otro.example")
    with patch.object(grammar, "_post", return_value={"matches": []}) as post:
        grammar.review(path, "fake", ["Hola."], "es", profile=local)
        grammar.review(path, "fake", ["Hola."], "es", profile=local)
        assert post.call_count == 1 and grammar.load(path, "es", mine) == {}
        grammar.review(path, "fake", ["Hola."], "es", profile=mine)
        assert post.call_count == 2
    saved = path.read_text(encoding="utf-8")
    assert "clave" not in saved and "lt.example" not in saved.lower(), saved
    warning = [0, 4, "Mal.", ["Adiós"], "X", "GRAMMAR"]
    path.write_text(json.dumps({"rules": grammar.RULES_ID, "lang": "es", "found": {
        "con aviso": [warning], "limpio": [], "roto": [[1, 2]], "raro": 7}}), encoding="utf-8")
    assert grammar.load(path, "es", local) == {"con aviso": [warning]}


def test_grammar_long_paragraph_is_reviewed_in_pieces():
    """Un párrafo más largo que una petición se quedaba sin revisar. Va por trozos que se solapan: cada aviso sale una
    vez, en su sitio del párrafo aunque haya emojis; si un trozo falla, el párrafo queda pendiente y solo se repite lo
    que falta."""
    from unittest.mock import patch
    from lnc.motor import grammar

    text = " ".join(f"Frase {n} 😀 con herror{n:02d} dentro." for n in range(40))
    path, limit, sent, fail = TMP / "larga.gramatica.json", 300, [], [True]

    def answer(base, fields):
        piece = fields["text"]
        sent.append(piece)
        if fail[0] and len(sent) == 3:
            raise grammar.GrammarError("sin red")
        return {"matches": [_lt_match(piece, word, word[1:]) for word in re.findall(r"herror\d\d", piece)]}

    with patch.object(grammar, "_post", side_effect=answer):
        try:
            grammar.review(path, "fake", [text, "Corto."], "es", limit=limit)
            raise AssertionError("no falló")
        except grammar.GrammarError:
            pass
        assert grammar.key(text) not in grammar.load(path, "es")
        first, fail[0] = sent[:], False
        sent.clear()
        done = grammar.review(path, "fake", [text, "Corto."], "es", limit=limit)
    assert not set(sent) & set(first[:2]) and max(len(p.encode("utf-16-le")) // 2 for p in first + sent) <= limit
    found = grammar.load(path, "es")[grammar.key(text)]
    assert [text[a:a + n] for a, n, *_ in found] == [f"herror{n:02d}" for n in range(40)], found
    assert (done.checked, done.matches, done.skipped) == (2, 40, 0), done
    assert grammar.pieces("a" * 41, 40) == [] == grammar.pieces("Hola. " + "a" * 41, 40)  # sin por dónde cortar


def test_grammar_server_start_problems_stop_waiting():
    """Con un Java viejo, el servidor muere al arrancar: se dice que hace falta Java 17 sin esperar el minuto."""
    import time

    from lnc.motor import grammar

    log = TMP / "languagetool.log"
    log.write_text("Exception in thread \"main\" java.lang.UnsupportedClassVersionError: org/languagetool/server",
                   encoding="utf-8")
    started = time.monotonic()
    try:
        grammar.ready("http://127.0.0.1:9", 60, str(log))
        message = ""
    except grammar.GrammarError as e:
        message = str(e)
    assert "Java 17" in message and time.monotonic() - started < 10, message


def _download_server(data):
    """urlopen falso de una descarga: como languagetool.org, responde 403 a quien llega con el nombre de Python."""
    import io
    import urllib.error

    class Reply(io.BytesIO):
        headers = {"Content-Length": str(len(data))}

    def urlopen(request, timeout):
        agent = request.get_header("User-agent") if hasattr(request, "get_header") else None
        if not agent or agent.startswith("Python-urllib"):
            raise urllib.error.HTTPError(str(request), 403, "Forbidden", {}, None)
        return Reply(data)
    return urlopen


def test_grammar_server_stops_with_the_process_it_launched():
    """El java de Oracle del PATH abre otro java y espera: al cerrar la app moría el primero y quedaba el servidor, con
    1 GB de memoria, en cada sesión que revisó la gramática. Aquí, un Python que abre otro."""
    import subprocess
    import sys
    from unittest.mock import patch

    from lnc.motor import grammar

    held = TMP / f"servidor-{time_ns()}.txt"
    server = "import sys, time; f = open(sys.argv[1], 'w'); time.sleep(60)"
    launcher = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {server!r}, sys.argv[1]])"
    proc = subprocess.Popen([sys.executable, "-c", launcher, str(held)])
    try:
        assert wait_for(held.exists)
        grammar.stop(proc)

        def released():  # Windows no deja borrar un archivo que un proceso vivo tiene abierto
            try:
                held.unlink(missing_ok=True)
            except PermissionError:
                return False
            return True
        assert wait_for(released, 5)
    finally:
        proc.kill()
    alone = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        with patch.object(grammar.subprocess, "run"):  # taskkill bloqueado en el equipo
            grammar.stop(alone)
        assert alone.wait(5) is not None
    finally:
        alone.kill()


def test_grammar_download_is_checked_and_replaced_whole():
    """La descarga se compara con el SHA256 oficial antes de descomprimirla y reemplaza la carpeta entera."""
    import hashlib
    import io

    from lnc.motor import grammar

    inside = f"LanguageTool-{grammar.LT_VERSION}/"
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(inside + "languagetool-server.jar", b"jar")
        z.writestr(inside + "libs/otra.jar", b"lib")
    base = TMP / "lt-descarga"
    (base / inside).mkdir(parents=True, exist_ok=True)
    (base / inside / "languagetool-server.jar").write_bytes(b"a medias")

    class Reply(io.BytesIO):
        headers = {"Content-Length": str(len(data.getvalue()))}

    saved = grammar.urllib.request.urlopen, grammar.LT_SHA256
    grammar.urllib.request.urlopen = _download_server(data.getvalue())
    try:
        try:
            grammar.download(base)
            refused = ""
        except grammar.GrammarError as e:
            refused = str(e)
        kept = (base / inside / "languagetool-server.jar").read_bytes()
        grammar.LT_SHA256 = hashlib.sha256(data.getvalue()).hexdigest()
        home = grammar.download(base)
    finally:
        grammar.urllib.request.urlopen, grammar.LT_SHA256 = saved
    assert "no coincide" in refused and kept == b"a medias", (refused, kept)
    assert (Path(home) / "languagetool-server.jar").read_bytes() == b"jar" and (Path(home) / "libs/otra.jar").is_file()
    assert sorted(p.name for p in base.iterdir()) == [inside.rstrip("/")], list(base.iterdir())


def test_window_grammar_check_fills_the_report():
    """«Revisar gramática» con un servidor propio: los avisos entran en el informe con su arreglo, y el párrafo
    arreglado los pierde. Sin Java, el motor local lo dice y no ejecuta nada; sin párrafos nuevos, no manda nada;
    lo que sigue en inglés no se manda."""
    from unittest.mock import patch
    from lnc.motor import grammar
    from lnc.ventana import app

    base, posts = "https://example.invalid", []

    def post(url, fields):
        assert url == base
        posts.append(fields)
        text = fields["text"]
        return {"matches": [_lt_match(text, "fue", "fueron")] if "fue" in text else []}

    root, window = visible_window()
    told, ran = [], []
    saved = app.shutil.which, app.messagebox.showinfo, window.run, grammar._post
    app.messagebox.showinfo = lambda title, message, **_: told.append(message)
    grammar._post = post
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                         convert.Block("p", 1, "Ellos fue a la casa."),
                                                         convert.Block("p", 1, "Todo bien."),
                                                         convert.Block("p", 1, "He said that he would never go back "
                                                                       "to the house where it all began.")], [0]))
        window.pdf = make_novel()
        window.settings["grammar"] = {"engine": "local"}
        app.shutil.which = lambda name: None
        window.run = lambda work, args, done, **options: ran.append(work) or True
        window.check_grammar()
        no_java = list(told)
        window.settings["grammar"] = {"engine": "custom", "url": base}
        window.run = lambda work, args, done, report=False, **options: done(
            work(*args, progress=lambda *_: None) if report else work(*args)) or True
        window.check_grammar()
        reviewed = window.status.text()
        found = [i for i in window.quality_report() if i.kind.startswith("grammar")]
        window.apply_edits([found[0].edit], "0")
        after = [i for i in window.quality_report() if i.kind.startswith("grammar")]
        sent = len(posts)
        told.clear()
        window.undo()
        window.check_grammar()  # lo de antes de arreglar ya estaba revisado
        window.book.blocks.append(convert.Block("p", 1, "a" * 41))  # ni partido cabe
        with patch.dict(grammar.LIMITS, custom=40):
            window.check_grammar()
        skipped = window.status.text()
    finally:
        app.shutil.which, app.messagebox.showinfo, window.run, grammar._post = saved
        window.close()
    assert ran == [] and "Java" in no_java[0], (ran, no_java)
    assert [(i.title, i.edit) for i in found] == [("Gramática: «fue»", (1, 2, "Ellos fueron a la casa."))], found
    assert after == [] and sent == 1 and "Ya está revisado" in told[0], (after, sent, told)
    assert "never" not in posts[0]["text"], posts  # sin traducir: revisarlo como español no sirve
    assert reviewed.startswith("Gramática: 2 párrafos revisados (1 sin avisos), 1 aviso"), reviewed
    assert "0 párrafos revisados" in skipped and "1 sin revisar por tamaño" in skipped, skipped
    assert ("grammar", "Gramática", "Revisar") in window.quality_kinds()


def _fake_esrgan(calls, stderr=b"", code=0):
    """subprocess.run falso de Real-ESRGAN: agranda la entrada -s veces con MuPDF y la escribe en -o."""
    import subprocess

    def run(args, **_):
        calls.append(args)
        if not code:
            src, dst, scale = args[args.index("-i") + 1], args[args.index("-o") + 1], int(args[args.index("-s") + 1])
            pix = pymupdf.Pixmap(src)
            pymupdf.Pixmap(pix, pix.width * scale, pix.height * scale, None).save(dst)
        return subprocess.CompletedProcess(args, code, b"", stderr)
    return run


def _picture(width, height, gray=False):
    pix = pymupdf.Pixmap(pymupdf.csGRAY if gray else pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pix.clear_with(180)
    return pix.tobytes("png")


def test_upscale_reaches_the_target_and_keeps_gray():
    """Se agranda lo justo (x2, x3 o x4) para llegar al tamaño del perfil y se reduce a él; la gris sigue gris; la que
    ya llega se salta. Sin Vulkan, el mensaje lo dice."""
    from lnc.motor import upscale

    calls = []
    saved = upscale.subprocess.run
    upscale.subprocess.run = _fake_esrgan(calls)
    try:
        done, failed = upscale.upscale_many(TMP, [(3, _picture(300, 400)), (5, _picture(300, 400, gray=True)),
                                                  (7, _picture(1200, 800))], 1000)
    finally:
        upscale.subprocess.run = saved
    sizes = [(k, pymupdf.Pixmap(d).width, pymupdf.Pixmap(d).height, pymupdf.Pixmap(d).n) for k, d in done]
    assert sizes == [(3, 750, 1000, 3), (5, 750, 1000, 1)] and failed == [], (sizes, failed)
    assert [c[c.index("-s") + 1] for c in calls] == ["3", "3"] and upscale.MODEL in calls[0], calls
    assert (upscale.scale_for(882, 1237, 1400), upscale.scale_for(400, 600, 2000), upscale.scale_for(1500, 9, 1400)) \
        == (2, 4, 0)
    upscale.subprocess.run = _fake_esrgan([], b"[0 Intel]\nvkCreateInstance failed -9\n", code=4294967295)
    try:
        upscale.upscale(TMP, _picture(300, 400), 1000)
        message = ""
    except upscale.UpscaleError as e:
        message = str(e)
    finally:
        upscale.subprocess.run = saved
    assert "Vulkan" in message, message


def test_upscale_keeps_the_good_ones_when_one_fails():
    """Una salida dañada, del tamaño que no es o sin su transparencia no llega al libro ni tumba a las demás, y al
    repetir solo se vuelve a hacer la que falló. Si lo que falla es la tarjeta gráfica, se para y queda lo ya hecho."""
    import subprocess
    from unittest.mock import patch

    from lnc.motor import upscale

    good, clear = _fake_esrgan([]), pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 90, 80), True)
    clear.clear_with()  # transparente: con un valor, MuPDF la deja opaca
    items = [(k, _picture(100 + k, 90)) for k in range(5)] + [(5, clear.tobytes("png")), (6, b"no es una imagen")]
    items.append((7, _picture(107, 90)))
    broken, runs = {101: "bytes", 102: "size", 103: "missing", 90: "opaque"}, []
    folders, workdir = [], upscale.tempfile.TemporaryDirectory

    def run(args, **options):
        width = pymupdf.Pixmap(args[args.index("-i") + 1]).width
        runs.append(width)
        done, out, how = good(args, **options), Path(args[args.index("-o") + 1]), broken.get(width)
        if how == "bytes":
            out.write_bytes(b"\x89PNG a medias")
        elif how == "size":
            out.write_bytes(_picture(width, 90))
        elif how == "missing":
            out.unlink()
        elif how == "opaque":  # con su canal, pero sin nada transparente
            out.write_bytes(pymupdf.Pixmap(pymupdf.Pixmap(_picture(width * 4, 320)), 1).tobytes("png"))
        return done

    def busy_disk(**options):
        folders.append(1)
        if len(folders) == 7:
            raise PermissionError(13, "ocupado")
        return workdir(**options)

    def no_gpu(args, **options):
        if pymupdf.Pixmap(args[args.index("-i") + 1]).width != 200:
            return subprocess.CompletedProcess(args, 1, b"", b"vkCreateInstance failed -9")
        return good(args, **options)

    with patch.object(upscale.subprocess, "run", run), patch.object(upscale.tempfile, "TemporaryDirectory", busy_disk):
        done, failed = upscale.upscale_many(TMP, items, 1200)
        first, broken = list(runs), {}
        again = upscale.upscale_many(TMP, items, 1200)
    with patch.object(upscale.subprocess, "run", no_gpu):
        kept, stopped = upscale.upscale_many(TMP, [(k, _picture(200 + k, 90)) for k in range(3)], 1200)
    assert [k for k, _ in done] == [0, 4] and [k for k, _ in failed] == [1, 2, 3, 5, 6, 7], ([k for k, _ in done], failed)
    assert "transparencia" in failed[3][1] and "leer" in failed[4][1] and all(why for _, why in failed), failed
    assert max(pymupdf.Pixmap(done[0][1]).irect[2:]) == 400, "a x4 no llega a 1200: se queda en 400"
    assert [k for k, _ in again[0]] == [0, 1, 2, 3, 4, 5, 7] and runs[len(first):] == [101, 102, 103, 90, 107], runs
    assert [k for k, _ in kept] == [0] and [k for k, _ in stopped] == [1, 2] and "Vulkan" in stopped[1][1], stopped


def test_upscale_download_keeps_only_what_is_used():
    """La descarga se compara con el SHA256 oficial y solo se descomprime el programa y los modelos que se usan."""
    import hashlib
    import io

    from lnc.motor import upscale

    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name in upscale.KEEP + ("onepiece_demo.mp4", "models/realesrgan-x4plus.bin"):
            z.writestr(name, name.encode())

    class Reply(io.BytesIO):
        headers = {"Content-Length": str(len(data.getvalue()))}

    base = TMP / "esrgan-descarga"
    saved = upscale.urllib.request.urlopen, upscale.ESR_SHA256
    upscale.urllib.request.urlopen = _download_server(data.getvalue())
    try:
        try:
            upscale.download(base)
            refused = ""
        except upscale.UpscaleError as e:
            refused = str(e)
        upscale.ESR_SHA256 = hashlib.sha256(data.getvalue()).hexdigest()
        home = Path(upscale.download(base))
    finally:
        upscale.urllib.request.urlopen, upscale.ESR_SHA256 = saved
    assert "no coincide" in refused, refused
    assert sorted(str(p.relative_to(home)).replace("\\", "/") for p in home.rglob("*") if p.is_file()) \
        == sorted(upscale.KEEP), list(home.rglob("*"))
    assert [p.name for p in base.iterdir()] == [home.name] and upscale.installed(base)


def test_window_improve_small_illustrations():
    """«Mejorar las pequeñas…» en «Ilustraciones…»: sin Real-ESRGAN pregunta antes de descargar; con él, mejora solo
    las que no llegan al tamaño del perfil, enseña el antes y el después y lo aceptado se deshace con un Ctrl+Z. La
    nueva queda guardada en la carpeta de ilustraciones (la revisión apunta ahí)."""
    from unittest.mock import patch

    from lnc.ventana import app
    from lnc.util import sidefiles
    from lnc.ventana import illustrations
    from lnc.motor import upscale

    small, big = _picture(300, 400), _picture(1600, 1200)
    root, window = visible_window()
    asked, ran, calls, shown = [], [], [], []
    saved = app.messagebox.askyesno, window.run, upscale.subprocess.run, window.confirm_image
    app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or False
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                         convert.Block("image", 2, image=small),
                                                         convert.Block("p", 2, "Texto."),
                                                         convert.Block("image", 3, image=big)], [0]))
        window.shrink_var.set(True)
        window.shrink_size_var.set(1400)
        window.run = lambda work, args, done, **options: ran.append(work) or True
        window.images_dialog()
        dialog = window.images_window
        actions = {a.text(): a for a in dialog.parts["improve_menu"].actions()}
        actions["Las pequeñas…"].trigger()
        no_download = (list(asked), list(ran))
        for name in upscale.KEEP:  # instalado
            (upscale.folder(sidefiles.SETTINGS.parent) / name).parent.mkdir(parents=True, exist_ok=True)
            (upscale.folder(sidefiles.SETTINGS.parent) / name).write_bytes(b"x")
        upscale.subprocess.run = _fake_esrgan(calls)
        window.run = lambda work, args, done, report=False, **options: done(
            work(*args, progress=lambda *_: None) if report else work(*args)) or True
        window.confirm_image = lambda k, new, batch=False, parent=None: shown.append((k, batch)) or "replace"
        dialog.parts["list"].setCurrentRow(1)
        actions["Esta ilustración"].trigger()  # la grande: ya llega
        big_note = dialog.parts["note"].text()
        actions["Las pequeñas…"].trigger()
        improved = window.book.blocks[1].image
        note = dialog.parts["note"].text()
        stored = [e for e in window.edits if e[0] == "image"]
        window.undo()
        undone = window.book.blocks[1].image
        other = _picture(310, 400)  # una falla: se dice cuál y por qué, y se repite solo esa
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                         convert.Block("image", 2, image=other),
                                                         convert.Block("image", 3, image=_picture(320, 400))], [0]))
        window.shrink_var.set(True)
        window.shrink_size_var.set(1400)
        first, made = list(shown), len(calls)
        asked.clear()
        shown.clear()
        real = upscale.upscale
        with patch.object(upscale, "upscale", lambda base, data, target: real(base, data, target) if data != other
                          or asked else (_ for _ in ()).throw(upscale.UpscaleError("No salió."))):
            app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or True
            window.improve_images([1, 2])
    finally:
        app.messagebox.askyesno, window.run, upscale.subprocess.run, window.confirm_image = saved
        window.close()
    assert len(asked) == 1 and "Ilustración 1 (página 2): No salió." in asked[0], asked
    assert shown == [(2, False), (1, False)], shown
    assert "45 MB" in no_download[0][0] and no_download[1] == [], no_download
    assert "Ya tiene buen tamaño" in big_note and made == 1, (big_note, calls)
    assert first == [(1, False)] and max(illustrations.image_size(improved)) == 1400, (first, illustrations.image_size(improved))
    assert "1 ilustración mejorada" in note, note
    assert stored and Path(stored[-1][2]).read_bytes() == improved and undone == small, stored


def test_updater_versions_and_releases():
    """Comparación de versiones, selección de release, URLs confiables, SHA256SUMS y frecuencia diaria."""
    from lnc.util import updater
    assert updater.is_newer("v0.5.0", "0.4.0")
    assert updater.is_newer("0.5.0", "0.5.0-beta.1")
    assert not updater.is_newer("0.4.0", "0.4.0")
    assert not updater.is_newer("0.3.9", "0.4.0")
    assert updater.parse_version("no-es-version") is None

    assert updater.trusted_url("https://github.com/rodriguezrobinj/LightScriptor/releases")
    assert updater.trusted_url("https://objects.githubusercontent.com/archivo.exe")
    assert not updater.trusted_url("http://github.com/inseguro.exe")
    assert not updater.trusted_url("https://evil.example/LightScriptor_0.5.0_x64-setup.exe")

    items = [
        {"tag_name": "v0.6.0", "draft": True, "assets": []},
        {"tag_name": "v0.4.0", "draft": False, "assets": []},
        {"tag_name": "v0.5.0", "draft": False, "prerelease": True, "name": "v0.5.0", "body": "- Mejora",
         "html_url": "https://github.com/rodriguezrobinj/LightScriptor/releases/tag/v0.5.0",
         "assets": [
             {"name": "LightScriptor_0.5.0_x64-setup.exe",
              "browser_download_url": "https://github.com/rodriguezrobinj/LightScriptor/releases/download/v0.5.0/LightScriptor_0.5.0_x64-setup.exe"},
             {"name": "LightScriptor-portable.zip",
              "browser_download_url": "https://github.com/rodriguezrobinj/LightScriptor/releases/download/v0.5.0/LightScriptor-portable.zip"},
             {"name": "SHA256SUMS.txt",
              "browser_download_url": "https://github.com/rodriguezrobinj/LightScriptor/releases/download/v0.5.0/SHA256SUMS.txt"},
         ]},
    ]
    rel = updater.pick_release(items, current="0.4.0")
    assert rel is not None and rel.version == "0.5.0" and rel.setup_name.endswith("-setup.exe"), rel
    assert rel.checksums_url.endswith("SHA256SUMS.txt") and rel.portable_url.endswith("-portable.zip")
    assert updater.pick_release(items, current="0.5.0") is None

    sums = updater.parse_checksums("a" * 64 + "  LightScriptor_0.5.0_x64-setup.exe\n" + "b" * 64 + " *otro.zip\n")
    assert sums["lightscriptor_0.5.0_x64-setup.exe"] == "a" * 64 and sums["otro.zip"] == "b" * 64

    # Build local («-dev», la del repo): nunca se autoactualiza; las de release.yml sí, una vez al día
    assert updater.APP_VERSION.endswith("-dev")
    assert not updater.should_auto_check({"check_updates": True, "last_update_check": 0}, now=100_000)
    orig_version = updater.APP_VERSION
    try:
        updater.APP_VERSION = "0.5.0"
        assert updater.should_auto_check({"check_updates": True, "last_update_check": 0}, now=100_000)
        assert not updater.should_auto_check({"check_updates": True, "last_update_check": 99_000}, now=100_000)
        assert not updater.should_auto_check({"check_updates": False, "last_update_check": 0}, now=100_000)
    finally:
        updater.APP_VERSION = orig_version

    port_dir = TMP / f"upd-port-{time_ns()}"
    (port_dir / "datos").mkdir(parents=True)
    inst_dir = TMP / f"upd-inst-{time_ns()}"
    inst_dir.mkdir(parents=True)
    assert updater.install_mode(False, port_dir / "LightScriptor.exe") == "source"
    assert updater.install_mode(True, port_dir / "LightScriptor.exe") == "portable"
    assert updater.install_mode(True, inst_dir / "LightScriptor.exe") == "installed"


def test_updater_notes_in_spanish():
    """Las notas automáticas de GitHub salían en inglés en el aviso de actualización («What's Changed», «by @x in»)."""
    from lnc.util import updater
    body = ("## What's Changed\n* fix: la app ya no se cae al azar by @alguien in "
            "https://github.com/a/b/pull/32\n* feat(editor): editor de CSS by @alguien in https://github.com/a/b/pull/33\n\n"
            "## New Contributors\n* @otra made their first contribution in https://github.com/a/b/pull/30\n\n"
            "**Full Changelog**: https://github.com/a/b/compare/v0.5.0...v0.5.1")
    notes = updater.spanish_notes(body)
    assert notes.splitlines()[:3] == ["## Novedades", "* La app ya no se cae al azar ([#32](https://github.com/a/b/pull/32))",
                                      "* Editor de CSS ([#33](https://github.com/a/b/pull/33))"], notes
    assert "## Personas que colaboran por primera vez" in notes and "@otra ([primer cambio](" in notes, notes
    assert "[Todos los cambios](https://github.com/a/b/compare/v0.5.0...v0.5.1)" in notes, notes
    assert not re.search(r"What's|by @|Full Changelog|made their", notes), notes
    assert updater.spanish_notes("### Novedades\n- Mejora") == "### Novedades\n- Mejora"


def test_updater_download_verifies_sha256():
    """download_setup valida SHA-256 contra SHA256SUMS.txt y rechaza un binario manipulado."""
    import hashlib
    import io
    from lnc.util import updater

    payload = b"MZ-instalador-de-prueba" * 64
    good_sha = hashlib.sha256(payload).hexdigest()
    rel = updater.Release(
        "0.5.0", "v0.5.0", "v0.5.0", "Notas",
        "https://github.com/rodriguezrobinj/LightScriptor/releases/tag/v0.5.0",
        "https://github.com/rodriguezrobinj/LightScriptor/releases/download/v0.5.0/LightScriptor_0.5.0_x64-setup.exe",
        "LightScriptor_0.5.0_x64-setup.exe", "",
        "https://github.com/rodriguezrobinj/LightScriptor/releases/download/v0.5.0/SHA256SUMS.txt",
        False,
    )

    class _FakeResp(io.BytesIO):
        def __init__(self, data, url):
            super().__init__(data)
            self._url = url
            self.headers = {"Content-Length": str(len(data))}

        def geturl(self):
            return self._url

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    def fake_open(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url.endswith("SHA256SUMS.txt"):
            return _FakeResp(f"{expected[0]}  {rel.setup_name}\n".encode("utf-8"), url)
        return _FakeResp(payload, url)

    dest = TMP / f"upd-dl-{time_ns()}"
    orig_open = updater.urllib.request.urlopen
    seen = []
    try:
        updater.urllib.request.urlopen = fake_open
        expected = [good_sha]
        out = updater.download_setup(rel, dest_dir=dest, on_progress=lambda d, t: seen.append((d, t)))
        assert out.is_file() and out.read_bytes() == payload and seen and seen[-1] == (len(payload), len(payload))

        # Cancelar a mitad: ni el instalador ni lo descargado se quedan
        try:
            updater.download_setup(rel, dest_dir=dest / "stop", cancel=lambda: True)
            assert False, "debió cancelar la descarga"
        except InterruptedError:
            assert not list((dest / "stop").iterdir())

        expected = ["0" * 64]
        try:
            updater.download_setup(rel, dest_dir=dest / "bad")
            assert False, "debió rechazar un SHA-256 distinto"
        except RuntimeError as e:
            assert "SHA-256" in str(e), e
        assert not (dest / "bad" / rel.setup_name).exists()

        # Sin suma para el instalador (SHA256SUMS.txt ausente o sin su nombre): no se descarga ni se ejecuta
        try:
            updater.download_setup(rel._replace(checksums_url=""), dest_dir=dest / "nosum")
            assert False, "debió rechazar un instalador sin SHA-256"
        except RuntimeError as e:
            assert "SHA-256" in str(e), e
        assert not (dest / "nosum").exists()
    finally:
        updater.urllib.request.urlopen = orig_open


def test_updater_runs_only_what_its_publisher_signed():
    """Antes de ejecutar una actualización, Windows dice quién la firma. Con un editor conocido, solo la suya; sin firma, de otro
    editor, alterada o sin poder comprobarla, no se ejecuta y sigue la versión instalada. Una versión que aún no conoce a su editor
    pregunta. Las firmas son dobles, salvo la de una DLL de Qt, que es de verdad."""
    import shutil
    from unittest.mock import patch
    import PySide6
    from lnc.util import authenticode, updater

    setup, launched = TMP / f"firma-{time_ns()}-setup.exe", []
    setup.write_bytes(b"MZ")

    def tried(state, who="", known=("LightScriptor SL",), accepted=False):
        launched.clear()
        with patch.object(authenticode, "verify", lambda path: authenticode.Signature(state, who)), patch.object(
                updater, "PUBLISHERS", known), patch.object(updater.subprocess, "Popen", launched.append):
            try:
                updater.launch_installer(setup, accepted)
            except RuntimeError as e:
                assert not launched
                return str(e)
            return "lanzado" if launched else ""
    assert tried(authenticode.VALID, "LightScriptor SL") == "lanzado"
    assert tried(authenticode.VALID, "Nombre Nuevo SL", ("LightScriptor SL", "Nombre Nuevo SL")) == "lanzado"  # certificado renovado
    assert "no lleva firma" in tried(authenticode.UNSIGNED, accepted=True)
    assert "«Otra SL»" in tried(authenticode.VALID, "Otra SL", accepted=True)
    for known in ((), ("LightScriptor SL",)):
        assert "no es válida" in tried(authenticode.INVALID, "LightScriptor SL", known, True)
        assert "no pudo comprobar" in tried(authenticode.UNAVAILABLE, known=known, accepted=True)
    assert "no se ejecuta" in tried(authenticode.UNSIGNED, known=()) and tried(authenticode.UNSIGNED, known=(), accepted=True) == "lanzado"
    assert "no se ejecuta" in tried(authenticode.VALID, "LightScriptor SL", ())
    if sys.platform == "win32":
        real, broken = Path(PySide6.__file__).parent / "Qt6Core.dll", TMP / f"rota-{time_ns()}.dll"
        good = authenticode.verify(real)  # sin red no se sabe si el certificado está revocado
        assert good.state in (authenticode.VALID, authenticode.UNAVAILABLE) and "QT" in good.publisher.upper(), good
        shutil.copyfile(real, broken)
        with open(broken, "r+b") as f:
            f.seek(5000)
            f.write(b"\0\1\2\3")
        assert authenticode.verify(broken).state == authenticode.INVALID and authenticode.verify(setup).state == authenticode.UNSIGNED


def test_window_update_dialog_and_menu():
    """Ayuda tiene «Buscar actualizaciones…», el diálogo respeta modo instalado/portable y guarda «Omitir»."""
    from lnc.ventana import app
    from lnc.util import updater
    from PySide6.QtWidgets import QToolButton

    settings = TMP / f"ajustes-upd-{time_ns()}.json"
    root, window = visible_window(settings)
    rel = updater.Release(
        "9.9.9", "v9.9.9", "v9.9.9", "### Novedades\n- Mejora",
        "https://github.com/rodriguezrobinj/LightScriptor/releases/tag/v9.9.9",
        "https://github.com/rodriguezrobinj/LightScriptor/releases/download/v9.9.9/LightScriptor_9.9.9_x64-setup.exe",
        "LightScriptor_9.9.9_x64-setup.exe", "", "", False,
    )
    orig_mode = updater.install_mode
    try:
        help_menu = next(b.menu() for b in window.root.findChildren(QToolButton) if b.text() == "Ayuda")
        assert any(a.text() == "Buscar actualizaciones…" for a in help_menu.actions())

        updater.install_mode = lambda: "installed"
        dlg = window.show_update_dialog(rel)
        assert dlg.parts["logo"] is not None and not dlg.parts["logo"].pixmap().isNull()
        assert dlg.parts["can_install"] and dlg.parts["action"].text() == "Actualizar ahora"
        dlg.parts["skip"].click()
        assert window.settings.get("skipped_update") == "v9.9.9"

        updater.install_mode = lambda: "portable"
        dlg2 = window.show_update_dialog(rel)
        assert not dlg2.parts["can_install"] and dlg2.parts["action"].text() == "Abrir página de descarga"
        dlg2.close()
    finally:
        updater.install_mode = orig_mode
        window.close()


def test_window_update_never_loses_text_and_can_be_cancelled():
    """«Actualizar ahora» cierra la aplicación: con texto sin guardar en el editor ni descarga; un fallo se dice y se
    puede reintentar; Cancelar para la descarga; un «No» al instalador sin editor conocido lo borra; y si la ventana no se cierra, el
    instalador no se lanza."""
    from unittest.mock import patch

    from lnc.util import updater
    from lnc.ventana import app

    release = updater.Release("9.9.9", "v9.9.9", "v9.9.9", "", "https://github.com/x", "https://github.com/x/setup.exe",
                              "setup.exe", "", "", False)
    root, window = visible_window()
    editor_book(window, chapters=1)
    told, failed, launched, downloads = [], [], [], []
    answers = {"download": None, "doubt": "¿Quién lo firma?", "install": False}

    def download(release, on_progress=None, cancel=None):
        downloads.append(1)
        return answers["download"](cancel)

    def broken(cancel):
        raise RuntimeError("Sin conexión")

    def endless(cancel):
        assert wait_until(cancel), "Cancelar no llegó a la descarga"
        raise InterruptedError

    def wait_until(condition):
        end = time.time() + 5
        while not condition() and time.time() < end:
            time.sleep(0.01)
        return condition()

    def whole(cancel):
        setup.write_bytes(b"MZ")
        return setup

    with tempfile.TemporaryDirectory(prefix="lnepub-") as tmp, \
            patch.object(updater, "install_mode", lambda: "installed"), \
            patch.object(updater, "download_setup", download), \
            patch.object(updater, "signature_doubt", lambda path: answers["doubt"]), \
            patch.object(updater, "launch_installer", lambda path, accepted: launched.append((path, accepted))), \
            patch.object(app.messagebox, "askyesno", lambda *_, **__: answers["install"]), \
            patch.object(app.messagebox, "showinfo", lambda title, text, **_: told.append(text)), \
            patch.object(app.messagebox, "showerror", lambda title, text, **_: failed.append(text)):
        setup = Path(tmp) / "setup.exe"
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        ed.sheet.textCursor().insertText("Sin guardar. ")
        win = window.show_update_dialog(release)
        parts = win.parts
        parts["action"].click()
        assert told == ["Guarda o cierra el editor de texto antes de instalar la actualización."], told
        assert not downloads and ed.dirty()
        ed.save()

        answers["download"] = broken
        parts["action"].click()
        assert wait_for(lambda: failed, 5) and failed == ["Sin conexión"], failed
        assert parts["action"].isEnabled() and parts["later"].text() == "Más tarde"

        answers["download"] = endless
        parts["action"].click()
        parts["later"].click()
        assert wait_for(lambda: parts["status"].text() == "Descarga cancelada.", 5), parts["status"].text()
        assert win.isVisible() and not launched

        answers["download"] = whole
        parts["action"].click()
        assert wait_for(lambda: parts["status"].text().startswith("No se instaló"), 5), parts["status"].text()
        assert not setup.exists() and win.isVisible() and not launched

        answers["doubt"] = ""
        asked = []
        with patch.object(window, "close", lambda: asked.append(1) and False):  # «No» al preguntar si cierra
            parts["action"].click()
            assert wait_for(lambda: asked, 5)
        assert not launched
        answers.update(doubt="¿Quién lo firma?", install=True)
        window.show_update_dialog(release).parts["action"].click()
        assert wait_for(lambda: launched, 5) and launched == [(setup, True)] and not root.winfo_exists()


def test_upscale_cmyk_picture_does_not_break_the_batch():
    """Una ilustración CMYK de un EPUB: el PNG de entrada de Real-ESRGAN no la admite y «Mejorar» caía con un
    ValueError de MuPDF que se llevaba las ya mejoradas. Se pasa a RGB."""
    import io
    from PIL import Image
    from lnc.motor import upscale
    buffer = io.BytesIO()
    Image.new("CMYK", (200, 150), (0, 50, 100, 0)).save(buffer, "JPEG")
    try:
        upscale.upscale(str(TMP / "sin-realesrgan"), buffer.getvalue(), 2000)
        raise AssertionError("sin Real-ESRGAN debía avisar")
    except upscale.UpscaleError as e:  # llega a ejecutar el programa: la conversión no falló antes
        assert "Real-ESRGAN" in str(e)


def test_updater_trusts_only_release_download_hosts():
    """*.githubusercontent.com dejaba pasar gist. y raw., donde publica cualquiera."""
    from lnc.util import updater
    assert updater.trusted_url("https://release-assets.githubusercontent.com/x/setup.exe")
    assert not updater.trusted_url("https://gist.githubusercontent.com/a/x/setup.exe")
    assert not updater.trusted_url("https://raw.githubusercontent.com/a/x/setup.exe")
