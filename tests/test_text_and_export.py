"""Pruebas de entrada .txt/.md/.html/carpetas, libro nuevo y exportación a .docx/.md/.txt."""

from pathlib import Path
from lnc.motor import convert
from tests.helpers import JPEG, time_ns

TMP = None


def test_read_markdown_with_frontmatter_formatting_and_image():
    folder = TMP / f"md-{time_ns()}"
    folder.mkdir()
    img = folder / "lamina.jpg"
    img.write_bytes(JPEG)
    md = folder / "novela.md"
    md.write_text(
        "---\n"
        "title: Crónicas del Viento\n"
        "author: A. Autor\n"
        "series: Viento\n"
        "volume: 2\n"
        "---\n\n"
        "# Prólogo\n\n"
        "El viento *susurraba* con **fuerza**.\n\n"
        "---\n\n"
        "![Lámina](lamina.jpg)\n\n"
        "# Capítulo 1\n\n"
        "## Escena A\n\n"
        "> Una carta antigua.\n",
        encoding="utf-8",
    )
    book = convert.analyze(md)
    assert book.title == "Crónicas del Viento" and book.author == "A. Autor"
    assert book.series == "Viento" and book.volume == "2"
    kinds = [b.kind for b in book.blocks]
    assert "heading" in kinds and "break" in kinds and "image" in kinds, kinds
    assert any("<i>susurraba</i>" in b.html and "<b>fuerza</b>" in b.html for b in book.blocks)
    assert len(book.candidates) == 2


def test_read_txt_and_html_and_chapters_folder():
    folder = TMP / f"caps-{time_ns()}"
    folder.mkdir()
    (folder / "cap_1.txt").write_text("Capítulo 1: Inicio\n\nPrimer párrafo.\n\n***\n\nSegundo párrafo.\n", encoding="utf-8")
    (folder / "cap_2.txt").write_text("Sin encabezado propio, el nombre del archivo sirve.\n", encoding="utf-8")
    (folder / "cap_10.html").write_text(
        "<html><head><title>Final</title></head><body><h1>Capítulo 10</h1><p>Texto en <em>cursiva</em> y <strong>negrita</strong>.</p></body></html>",
        encoding="utf-8",
    )
    book = convert.analyze(folder)
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert titles == ["Capítulo 1: Inicio", "cap_2", "Capítulo 10"], titles
    assert any("<i>cursiva</i>" in b.html and "<b>negrita</b>" in b.html for b in book.blocks)


def test_export_docx_markdown_txt_and_roundtrip():
    src = TMP / f"blanco-{time_ns()}.md"
    convert.create_blank_file(src, title="Mi Novela", author="Autora")
    book = convert.analyze(src)
    book.blocks.append(convert.Block("p", 2, "Párrafo con <i>cursiva</i> y <b>negrita</b>."))
    book.blocks.append(convert.Block("image", 3, image=JPEG))
    # nombres que no parecen de capítulo: al reabrir, solo los delata el estilo de Word
    chapters = list(zip(book.candidates, ("Llegada al puerto", "La tormenta"), strict=True))

    out_docx = TMP / f"salida-{time_ns()}.docx"
    convert.write_docx(book, chapters, out_docx)
    reopened = convert.analyze(out_docx)
    assert reopened.title == "Mi Novela"
    titles = [(convert._plain(b), b.tag) for b in reopened.blocks if b.kind == "heading"]
    assert titles == [("Llegada al puerto", "h1"), ("La tormenta", "h1")] and len(reopened.candidates) == 2, titles
    assert any("cursiva" in convert._plain(b) for b in reopened.blocks)
    assert any(b.kind == "image" for b in reopened.blocks)

    out_md = TMP / f"salida-{time_ns()}.md"
    convert.write_text(book, chapters, out_md, markdown=True)
    md_text = out_md.read_text(encoding="utf-8")
    assert "title: Mi Novela" in md_text and "# Llegada al puerto" in md_text
    assert "\nPárrafo con *cursiva* y **negrita**.\n" in md_text, md_text

    out_txt = TMP / f"salida-{time_ns()}.txt"
    convert.write_text(book, chapters, out_txt, markdown=False)
    txt = out_txt.read_text(encoding="utf-8")
    assert "Llegada al puerto" in txt and "Párrafo con cursiva y negrita." in txt


def test_cli_convertir_lote_calidad_y_omnibus():
    import io
    import json
    from contextlib import redirect_stdout
    from lnc.sesion import cli

    assert cli.is_cli_argv(["convertir", "libro.pdf"])
    assert not cli.is_cli_argv(["libro.pdf"])
    assert not cli.is_cli_argv(["--comprobar-chromium", "out.txt"])

    folder = TMP / f"cli-{time_ns()}"
    folder.mkdir()
    src1 = folder / "tomo1.md"
    src2 = folder / "tomo2.md"
    convert.create_blank_file(src1, title="Serie Tomo 1", author="Autor")
    convert.create_blank_file(src2, title="Serie Tomo 2", author="Autor")

    out_epub = folder / "uno.epub"
    assert cli.main(["convertir", str(src1), "-o", str(out_epub), "--perfil", "kindle"]) == 0
    assert out_epub.is_file() and not convert.check_epub(out_epub)

    out_docx = folder / "uno.docx"
    assert cli.main(["convertir", str(src1), "-o", str(out_docx), "--formato", "docx"]) == 0
    assert out_docx.is_file()

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli.main(["calidad", str(src1), "--json"])
    assert rc == 0
    report = json.loads(buf.getvalue())
    assert report["titulo"] == "Serie Tomo 1" and report["capitulos"] == 2

    out_dir = folder / "lote_out"
    out_dir.mkdir()
    assert cli.main(["lote", str(folder), "-o", str(out_dir), "--formato", "txt"]) == 0
    assert (out_dir / "tomo1.txt").is_file() and (out_dir / "tomo2.txt").is_file()

    out_omni = folder / "omni.epub"
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert cli.main(["omnibus", str(src1), str(src2), "-o", str(out_omni), "--titulo", "Integral"]) == 0
    # tomos sin portada: el autor llena su portadilla y check_epub no ve capítulos vacíos
    assert out_omni.is_file() and "AVISO" not in buf.getvalue(), buf.getvalue()

    # Nunca pisa el original: Markdown a Markdown sale con « (LNC)»; -o al mismo archivo, error sin tocarlo
    before = src1.read_bytes()
    assert cli._default_output(src1, "md").name == "tomo1 (LNC).md"
    assert cli._default_output(src1, "kepub").name == "tomo1.kepub.epub"
    assert cli.main(["convertir", str(src1), "-o", str(src1), "--formato", "md"]) == 1
    assert cli.main(["omnibus", str(src1), str(src2), "-o", str(src2)]) == 1
    assert src1.read_bytes() == before

    # Si el TXT ya existe, podría ser un original homónimo y se conserva al repetir el lote.
    again = folder / "otra"
    again.mkdir()
    for name in ("tomo1.md", "tomo2.md"):
        (again / name).write_bytes((folder / name).read_bytes())
    assert cli.main(["lote", str(again), "--formato", "txt"]) == 0
    prior = (again / "tomo1.txt").read_bytes()
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert cli.main(["lote", str(again), "--formato", "txt"]) == 0
    assert (again / "tomo1.txt").read_bytes() == prior
    assert "tomo1.md -> tomo1 (LNC).txt" in buf.getvalue(), buf.getvalue()


def test_cli_epub_style_rebuilds_or_keeps_an_epub():
    """--estilo-epub app rehace un EPUB con el estilo de la app, también por lote y con una revisión que lo tenía como
    era; original lo deja como es aunque su revisión lo rehiciera. Un tomo que no es un EPUB no decide el de la serie."""
    import json
    import zipfile
    from lnc.sesion import cli, conversion, fields, review
    from tests.helpers import sigil_epub

    folder = TMP / f"cli-epub-{time_ns()}"
    folder.mkdir()
    src = sigil_epub(folder / "Sigil - Volumen 14.epub")

    def names(path):
        assert not convert.check_epub(path), convert.check_epub(path)
        with zipfile.ZipFile(path) as z:
            return set(z.namelist())

    def run(*args):
        out = folder / "salida" / f"{time_ns()}.epub"
        assert cli.main(["convertir", str(src), "-o", str(out), *args]) == 0
        return names(out)

    theirs = "OEBPS/Styles/style.css"
    assert theirs in run() and theirs not in run("--estilo-epub", "app")
    assert cli.main(["lote", str(folder), "-o", str(folder / "lote"), "--estilo-epub", "app"]) == 0
    batch = list((folder / "lote").glob("*.epub"))
    assert len(batch) == 1 and theirs not in names(batch[0]), batch

    book, chapters, removed, state = conversion._prepare(src, {"style": "Moderno", "epub_style": fields.EPUB_STYLE_APP})
    options = conversion._write_options(state)
    assert (options["style"], options["rebuild_epub"]) == ("Moderno", True), options
    saved = {"faithful": True, "blocks": len(book.blocks), "rows": {}, "edits": [], "pdf": review._fingerprint(src),
             "style": "Moderno", "epub_style": fields.EPUB_STYLE_APP}
    path = review._review_path(src)  # su revisión lo rehacía, con su propio CSS: original no lo lleva, y app sí
    path.write_text(json.dumps({**saved, "css_overrides": {"OEBPS/style.css": "p.mio { color: red; }"}}), encoding="utf-8")
    for chosen, style, files in ((fields.EPUB_STYLE_ORIGINAL, convert.ORIGINAL, 0), (fields.EPUB_STYLE_APP, "Moderno", 1)):
        reviewed, *_, state = conversion._prepare(src, {}, chosen)
        assert (conversion._write_options(state)["style"], len(reviewed.css_overrides)) == (style, files), state
    assert theirs in run("--estilo-epub", "original") and theirs not in run()
    path.unlink()

    for faithful, expected in ((False, None), (True, fields.EPUB_STYLE_APP)):
        neighbour = {"series": book.series, "volume": "13", "epub_style": fields.EPUB_STYLE_APP, "faithful": faithful}
        (folder / "Sigil - Volumen 13.lnepub.json").write_text(json.dumps(neighbour), encoding="utf-8")
        assert review.inherited_for(src, book).get("epub_style") == expected, faithful


def test_cli_theme_weight_limit_and_web_page():
    """--theme da el EPUB de ese tema, --budget-mb lo deja por debajo del tope (o avisa) y --export html saca la página
    web, también en una carpeta que aún no existe. Un tema que no existe y una opción que ese formato no puede cumplir
    se dicen sin escribir nada."""
    import io
    import zipfile
    from contextlib import redirect_stderr, redirect_stdout
    from lnc.motor import design
    from lnc.sesion import cli
    from tests.test_artwork_engine import _bytes, _painting

    home = TMP / f"cli-tema-{time_ns()}"
    home.mkdir()
    src, folder = home / "tomo.md", home / "salida"
    (home / "lamina.jpg").write_bytes(_bytes(_painting(1100, 1600)))
    src.write_text("# Capítulo 1\n\nTexto del capítulo.\n\n![](lamina.jpg)\n\nOtro párrafo.\n", encoding="utf-8")

    def run(name, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["convertir", str(src), "-o", str(folder / name), *args])
        return code, out.getvalue() + err.getvalue()

    def css(name):
        with zipfile.ZipFile(folder / name) as z:
            return "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".css"))

    assert run("normal.epub")[0] == 0
    assert cli._theme("ciencia ficcion") == cli._theme("Ciencia ficción")
    code, said = run("tema.epub", "--theme", "minimalista")
    assert code == 0 and "AVISO" not in said, said
    shared = home / "propio.lnstyle"
    design.export_theme(design.gallery_theme("Minimalista"), shared)
    assert run("archivo.epub", "--tema", str(shared))[0] == 0
    assert css("tema.epub") == css("archivo.epub") != css("normal.epub")

    whole = (folder / "normal.epub").stat().st_size
    code, said = run("justo.epub", "--budget-mb", f"{whole * 0.8 / 1e6:.3f}")
    assert code == 0 and "AVISO" not in said and (folder / "justo.epub").stat().st_size <= whole * 0.8, said
    code, said = run("imposible.epub", "--peso-mb", "0,001")
    weight = f"{(folder / 'imposible.epub').stat().st_size / 1e6:.2f}".replace(".", ",")
    assert code == 0 and f"AVISO: Pesa {weight} MB: ni" in said, said  # decía «Pesa 0,0 MB: … no baja de 0,001 MB»

    assert run("web.html", "--export", "html")[0] == 0
    page = (folder / "web.html").read_text(encoding="utf-8")
    assert "Texto del capítulo." in page and "data:image/" in page

    for args, reason in ((("--tema", "Inventado"), "Ciencia ficción"), (("--tema", "Misterio", "--formato", "docx"), "--tema"),
                         (("--peso-mb", "5", "--formato", "pdf"), "--peso-mb")):
        code, said = run("nada.out", *args)
        assert code == 1 and reason in said and not (folder / "nada.out").exists(), (args, said)


def test_cli_keeps_the_corrections_of_a_reviewed_book():
    """lote, convertir, omnibus y calidad leen cada libro con su revisión, y encima va solo lo que pide la orden: lote
    pisaba el EPUB revisado con el texto sin corregir. Si la revisión ya no encaja con el archivo, el EPUB que hay se
    queda como está; sin EPUB, sale con un aviso. Entre dos originales con el mismo destino va el que tiene revisión."""
    import io
    import json
    import zipfile
    from contextlib import redirect_stderr, redirect_stdout
    from lnc.motor import series
    from lnc.sesion import cli

    folder = TMP / f"cli-revision-{time_ns()}"
    folder.mkdir()
    src, epub = folder / "tomo.md", folder / "tomo.epub"
    src.write_text("# Uno\n\nTexto con herror.\n\n# Dos\n\nOtro.\n", encoding="utf-8")
    (folder / "tomo.docx").write_bytes(b"el Word exportado, que comparte destino")
    series.review_path(src).write_text(json.dumps({
        "pdf": series.files.fingerprint(src), "blocks": 4, "edits": [[1, 2, "Texto sin error."]], "title": "Mi título",
        "rows": {"0": ["Capítulo", "Primero", ""], "2": ["Capítulo", "Dos", ""]}, "style": "Moderno", "kepub": True,
        "css_overrides": {"OEBPS/style.css": "p.mio { color: red; }"}}), encoding="utf-8")

    def run(*args):
        said = io.StringIO()
        with redirect_stdout(said), redirect_stderr(said):
            code = cli.main([*map(str, args)])
        return code, said.getvalue()

    def read(path):
        with zipfile.ZipFile(path) as z:
            return "".join(z.read(n).decode() for n in z.namelist() if n.endswith((".xhtml", ".css")))

    modern = "body { font-family: sans-serif"
    code, said = run("lote", folder)
    text = read(folder / "tomo.kepub.epub")  # el que pide su revisión
    assert code == 0 and "tomo.docx" in said and not epub.exists(), said
    assert "Texto sin error." in text and "Primero" in text and "p.mio" in text and modern in text
    code, said = run("lote", folder, "--formato", "epub", "--estilo", "Clásico")
    text = read(epub)
    assert code == 0 and "Texto sin error." in text and modern not in text and "koboSpan" not in text, said
    assert "Mi título" in run("calidad", src)[1]
    assert run("omnibus", src, src, "-o", folder / "dos.epub", "--formato", "epub")[0] == 0
    assert read(folder / "dos.epub").count("Texto sin error.") == 2

    before = epub.read_bytes()
    src.write_text("# Uno\n\nLa versión nueva del grupo.\n", encoding="utf-8")
    code, said = run("lote", folder, "--formato", "epub")
    assert code == 1 and "tus correcciones" in said and epub.read_bytes() == before, said
    epub.unlink()
    code, said = run("lote", folder, "--formato", "epub")
    assert code == 0 and "AVISO: Su revisión" in said and "versión nueva" in read(epub), said


def test_cli_batch_takes_ebooks_and_never_its_own_exports():
    """lote convierte lo mismo que «Convertir carpeta…», también Kindle y FB2, y no toma por libro lo que exportó la app:
    el PDF «Libro (A5)», ni el Word junto a su EPUB, que salía elegido y pisaba el EPUB original. --tamano-pdf vale
    también en lote y omnibus."""
    import io
    import zipfile
    from contextlib import redirect_stderr, redirect_stdout

    import pymupdf
    from lnc.sesion import cli
    from tests.test_ebook_input import _fb2

    folder, out = (TMP / f"{n}-{time_ns()}" for n in ("cli-lote", "cli-lote-salida"))
    folder.mkdir()
    (folder / "ruso.fb2").write_text(_fb2(), encoding="utf-8")
    with zipfile.ZipFile(folder / "zip.fb2.zip", "w") as z:
        z.writestr("zip.fb2", _fb2())
    (folder / "tomo.md").write_text("# Uno\n\nHola.\n", encoding="utf-8")
    (folder / "tomo (A5).pdf").write_bytes(b"un PDF que genero la app")
    (folder / "suelto.txt").write_text("Capítulo 1\n\nHola.\n", encoding="utf-8")
    book = convert.analyze(folder / "tomo.md")
    original = folder / "original.epub"
    convert.write_epub(book, [(0, "Uno")], original)
    for name in ("original.docx", "tomo.docx"):
        convert.write_docx(book, [(0, "Uno")], folder / name)
    before = original.read_bytes()

    def run(*args):
        said = io.StringIO()
        with redirect_stdout(said), redirect_stderr(said):
            code = cli.main([*map(str, args)])
        return code, said.getvalue()

    code, said = run("lote", folder)
    made = {line[4:].split(" -> ")[0] for line in said.splitlines() if line.startswith("OK: ")}
    assert code == 0 and made == {"ruso.fb2", "zip.fb2.zip", "tomo.md", "suelto.txt", "original.epub"}, said
    assert original.read_bytes() == before and (folder / "original (LNC).epub").is_file(), said

    single = folder / "solo"
    single.mkdir()
    (single / "tomo.md").write_bytes((folder / "tomo.md").read_bytes())
    assert run("lote", single, "-o", out, "--formato", "pdf", "--tamano-pdf", "A4")[0] == 0
    assert run("omnibus", single / "tomo.md", single / "tomo.md", "-o", out / "dos.pdf", "--formato", "pdf",
               "--tamano-pdf", "A4")[0] == 0
    for name in ("tomo.pdf", "dos.pdf"):
        with pymupdf.open(out / name) as doc:
            assert round(doc[0].rect.width) == 595, (name, doc[0].rect)


def test_cli_omnibus_preserves_an_existing_output_if_any_review_is_stale():
    import io
    import json
    from contextlib import redirect_stderr, redirect_stdout
    from lnc.motor import series
    from lnc.sesion import cli

    folder = TMP / f"cli-omnibus-desfasado-{time_ns()}"
    folder.mkdir()
    clean, stale, out = (folder / name for name in ("uno.md", "dos.md", "existente.epub"))
    clean.write_text("# Uno\n\nTexto limpio.\n", encoding="utf-8")
    stale.write_bytes(clean.read_bytes())
    series.review_path(stale).write_text(json.dumps({
        "pdf": series.files.fingerprint(stale), "rows": {}, "blocks": 2,
        "edits": [[1, 2, "Texto corregido."]]}), encoding="utf-8")
    stale.write_text("# Dos\n\nVersión nueva.\n", encoding="utf-8")
    before = b"recopilatorio con las correcciones"
    out.write_bytes(before)
    args = ["omnibus", str(clean), str(stale), "-o"]
    said = io.StringIO()
    with redirect_stdout(said), redirect_stderr(said):
        assert cli.main([*args, str(out)]) == 1, said.getvalue()
    assert out.read_bytes() == before and stale.name in said.getvalue() and "tus correcciones" in said.getvalue()

    new = folder / "nuevo.txt"
    said = io.StringIO()
    with redirect_stdout(said):
        assert cli.main([*args, str(new), "--formato", "txt"]) == 0
    assert f"{stale.name}: Su revisión" in said.getvalue() and "Versión nueva." in new.read_text(encoding="utf-8")


def test_cli_outputs_preserve_originals_with_the_same_name():
    """Con un PDF y un Word del mismo nombre se convierte uno, se dice cuál se omite y no se pisa ningún original."""
    import io
    from contextlib import redirect_stdout
    import pymupdf
    from lnc.sesion import cli
    from tests.test_docx_input import _make_docx

    folder = TMP / f"cli-colision-{time_ns()}"
    folder.mkdir()
    pdf, word = folder / "Saga.pdf", folder / "Saga.docx"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((70, 70), "Texto del PDF original.")
        doc.save(pdf)
    _make_docx(word, "<w:p><w:r><w:t>Texto del Word original.</w:t></w:r></w:p>")
    before = pdf.read_bytes(), word.read_bytes()

    for _ in range(2):  # el segundo lote renueva lo que sacó el primero
        said = io.StringIO()
        with redirect_stdout(said):
            assert cli.main(["lote", str(folder), "--formato", "pdf"]) == 0
        assert "OMITIDO: Saga.pdf" in said.getvalue(), said.getvalue()
        assert (pdf.read_bytes(), word.read_bytes()) == before
        assert [p.name for p in folder.glob("*.pdf") if p != pdf] == ["Saga (LNC).pdf"]

    original_text = folder / "Saga.txt"
    original_text.write_text("Texto de otro original.", encoding="utf-8")
    assert cli.main(["convertir", str(word), "--formato", "txt"]) == 0
    assert original_text.read_text(encoding="utf-8") == "Texto de otro original."
    assert "Texto del Word original." in (folder / "Saga (LNC).txt").read_text(encoding="utf-8")
    alias = folder / "alias.pdf"
    alias.hardlink_to(pdf)
    assert cli.main(["convertir", str(pdf), "-o", str(alias), "--formato", "pdf"]) == 1
    assert cli.main(["omnibus", str(word), str(pdf), "-o", str(alias), "--formato", "pdf"]) == 1
    assert (pdf.read_bytes(), word.read_bytes()) == before and alias.read_bytes() == before[0]

    epub = folder / "Saga.epub"
    epub.write_bytes(b"archivo EPUB original sin marca de LightScriptor")
    original_epub = epub.read_bytes()
    assert cli.main(["convertir", str(word), "--formato", "epub"]) == 0
    assert epub.read_bytes() == original_epub and (folder / "Saga (LNC).epub").is_file()
    # el « (LNC)» de otro tampoco: con el primer nombre ocupado, iba encima del segundo
    (folder / "Saga (LNC).epub").write_bytes(b"de otro")
    assert cli.main(["convertir", str(word), "--formato", "epub"]) == 0
    assert (folder / "Saga (LNC).epub").read_bytes() == b"de otro" and (folder / "Saga 2 (LNC).epub").is_file()


def test_cli_quality_uses_the_saved_review():
    """calidad da los avisos de la ventana: con el diccionario, el idioma y los capítulos de la revisión, y sin los
    ignorados."""
    import io
    import json
    from contextlib import redirect_stdout
    from lnc.motor import series
    from lnc.sesion import cli

    folder = TMP / f"cli-calidad-{time_ns()}"
    folder.mkdir()
    src = folder / "tomo.md"
    src.write_text("# Capítulo 1\n\nLa vieja brujula del barco apuntaba siempre al norte.\n\n# Capítulo 3\n\n"
                   "She was walking with the others and they were very tired of it.\n", encoding="utf-8")

    def report(**state):
        if state:
            series.review_path(src).write_text(json.dumps({
                "pdf": series.files.fingerprint(src), "blocks": 4, "edits": [],
                "rows": {"0": ["Capítulo", "Capítulo 1", ""], "2": ["Capítulo", "Capítulo 3", ""]}, **state}), encoding="utf-8")
        said = io.StringIO()
        with redirect_stdout(said):
            assert cli.main(["calidad", str(src), "--json"]) == 0
        found = json.loads(said.getvalue())
        return found["capitulos"], {i["tipo"] for i in found["avisos"]}

    plain = report()
    assert plain[0] == 2 and {"unknown-word", "english", "gap"} <= plain[1], plain
    assert "unknown-word" not in report(words=["brujula"])[1]
    assert "english" not in report(lang="en")[1]
    assert "gap" not in report(ignored=[["gap", "Capítulo 3"]])[1]
    count, kinds = report(rows={"0": ["Capítulo", "Capítulo 1", ""], "2": ["Subtítulo", "Capítulo 3", ""]})
    assert count == 1 and "gap" not in kinds, (count, kinds)


def test_custom_dictionary_and_cover_tools():
    """Diccionario Hunspell propio (.dic + .aff), recorte de portada 2:3 y estilos de portada con título."""
    import pymupdf
    from PIL import Image
    import io

    # Diccionarios disponibles y cambio seguro con validación
    dicts = convert.available_dictionaries()
    assert any(code == "es_ES" for code, _ in dicts), dicts
    assert not convert.set_dictionary(str(TMP / "no-existe.dic"))
    custom = TMP / f"es_MX_{time_ns()}"
    custom.with_suffix(".aff").write_text("SET UTF-8\n", encoding="utf-8")
    custom.with_suffix(".dic").write_text("2\nchamba\ncomputadora\n", encoding="utf-8")
    try:
        assert convert.set_dictionary(str(custom.with_suffix(".dic")))
        from lnc.motor.quality.spelling import correct
        assert correct("chamba") and not correct("inexistente")
        assert [w for w, _, _ in convert.unknown_words(["la chamba inexistente"])] == ["inexistente"]
    finally:
        assert convert.set_dictionary("")  # vuelve al diccionario español integrado

    # Recorte 2:3 desde imagen apaisada
    buf = io.BytesIO()
    Image.new("RGB", (1200, 600), (40, 80, 120)).save(buf, "JPEG")
    cropped = convert.crop_cover_2_3(buf.getvalue(), focus="center")
    pix = pymupdf.Pixmap(cropped)
    assert abs((pix.width / pix.height) - (2 / 3)) < 0.02, (pix.width, pix.height)

    # Todos los estilos de portada tipográfica generan JPEG válidos 2:3
    book = convert.new_blank_book("La Torre", "Autora")
    book.series, book.volume, book.publisher = "Crónicas", "3", "Fansub X"
    for style in convert.COVER_STYLES:
        img = convert.text_cover(book, style=style)
        p = pymupdf.Pixmap(img)
        assert p.width == 1200 and p.height == 1800, (style, p.width, p.height)


def test_text_inputs_complex_structure_glued_labels_front_matter_and_gap():
    """Casos hostiles en MD, TXT y HTML: etiquetas pegadas ('Capítulo4'), 'CAPÍTULO UNO:', preliminares,
    separadores, encabezados multinivel, prosa que empieza por 'Parte' y hueco de numeración con aviso 'gap'."""
    # 1) TXT con preliminares, etiqueta pegada, etiqueta terminada en ':', separadores y falsa frase 'Parte de...'.
    txt_path = TMP / f"complejo-{time_ns()}.txt"
    txt_path.write_text(
        "Sinopsis\n\n"
        "Resumen breve antes del libro.\n\n"
        "Prólogo\n\n"
        "Parte de mí quería regresar antes del anochecer.\n\n"
        "* * *\n\n"
        "CAPÍTULO UNO:\n"
        "El despertar del alba\n\n"
        "La lluvia cesó al fin sobre el tejado.\n\n"
        "---\n\n"
        "Capítulo 2: El puente\n\n"
        "Caminaron en silencio hasta el amanecer.\n\n"
        "Capítulo4: La torre\n\n"
        "El viento soplaba con fuerza desde el norte.\n",
        encoding="utf-8",
    )
    txt_book = convert.analyze(txt_path)
    txt_titles = [convert._plain(txt_book.blocks[k]) for k in txt_book.candidates]
    assert txt_titles == [
        "Prólogo",
        "CAPÍTULO UNO: El despertar del alba",
        "Capítulo 2: El puente",
        "Capítulo4: La torre",
    ], txt_titles
    assert not any(
        b.kind == "heading" and "Parte de mí" in convert._plain(b) for b in txt_book.blocks
    ), [convert._plain(b) for b in txt_book.blocks if b.kind == "heading"]
    assert sum(b.kind == "break" for b in txt_book.blocks) == 2
    txt_gaps = [i for i in convert.quality_report(txt_book) if i.kind == "gap"]
    assert len(txt_gaps) == 1 and "Falta el capítulo 3" in txt_gaps[0].problem, txt_gaps

    # 2) Markdown multinivel con preliminares, separadores, etiquetas pegadas y hueco Cap.1 -> Cap.2 -> Cap.4.
    md_path = TMP / f"complejo-{time_ns()}.md"
    md_path.write_text(
        "---\n"
        "title: Crónica Hostil\n"
        "author: Elena Vidal\n"
        "---\n\n"
        "# Sinopsis\n\n"
        "Texto preliminar de presentación.\n\n"
        "# Personajes\n\n"
        "Lista breve de protagonistas.\n\n"
        "# CAPÍTULO UNO: El inicio\n\n"
        "Primer párrafo de la novela.\n\n"
        "## El lado de Alba\n\n"
        "### Nota breve\n\n"
        "Texto del subtítulo.\n\n"
        "***\n\n"
        "# Capítulo 2: La bruma\n\n"
        "Segundo capítulo con prosa normal.\n\n"
        "# Capítulo4: El regreso\n\n"
        "Cuarto capítulo tras un hueco.\n",
        encoding="utf-8",
    )
    md_book = convert.analyze(md_path)
    md_titles = [convert._plain(md_book.blocks[k]) for k in md_book.candidates]
    assert md_titles == [
        "CAPÍTULO UNO: El inicio",
        "Capítulo 2: La bruma",
        "Capítulo4: El regreso",
    ], md_titles
    md_subs = [convert._plain(b) for k, b in enumerate(md_book.blocks) if b.kind == "heading" and k not in md_book.candidates]
    for s in ("Sinopsis", "Personajes", "El lado de Alba", "Nota breve"):
        assert s in md_subs, (s, md_subs)
    md_gaps = [i for i in convert.quality_report(md_book) if i.kind == "gap"]
    assert len(md_gaps) == 1 and "Falta el capítulo 3" in md_gaps[0].problem, md_gaps

    # 3) HTML con <h1> de capítulos, <h2>/<h3> de subtítulos, preliminares, <hr/> y hueco de numeración.
    html_path = TMP / f"complejo-{time_ns()}.html"
    html_path.write_text(
        "<html><head><title>Crónica HTML</title></head><body>"
        "<h1>Créditos</h1><p>Traducción de prueba.</p>"
        "<h1>Capítulo 1: Alba</h1><p>Texto inicial.</p>"
        "<h2>El lado de Beretta</h2><p>Texto secundario.</p>"
        "<hr/>"
        "<h1>Capítulo 2: Niebla</h1><p>Más prosa.</p>"
        "<h3>Escena menor</h3><p>Detalle breve.</p>"
        "<h1>Capítulo4: Cierre</h1><p>Texto final.</p>"
        "</body></html>",
        encoding="utf-8",
    )
    html_book = convert.analyze(html_path)
    html_titles = [convert._plain(html_book.blocks[k]) for k in html_book.candidates]
    assert html_titles == [
        "Capítulo 1: Alba",
        "Capítulo 2: Niebla",
        "Capítulo4: Cierre",
    ], html_titles
    html_subs = [convert._plain(b) for k, b in enumerate(html_book.blocks) if b.kind == "heading" and k not in html_book.candidates]
    for s in ("Créditos", "El lado de Beretta", "Escena menor"):
        assert s in html_subs, (s, html_subs)
    assert any(b.kind == "break" for b in html_book.blocks)
    html_gaps = [i for i in convert.quality_report(html_book) if i.kind == "gap"]
    assert len(html_gaps) == 1 and "Falta el capítulo 3" in html_gaps[0].problem, html_gaps





def test_html_book_title_in_h1_keeps_h2_chapters():
    # Un único <h1> con el título del libro: los capítulos van en <h2> y no deben perderse
    page = TMP / f"libro-h1-{time_ns()}.html"
    page.write_text(
        "<html><body><h1>El Archivista de Lunaria</h1><p>Una novela breve.</p>"
        "<h2>Capítulo 1: Alba</h2><p>Primera prosa.</p><h2>Capítulo 2: Niebla</h2><p>Segunda prosa.</p>"
        "</body></html>", encoding="utf-8")
    book = convert.analyze(page)
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert titles == ["El Archivista de Lunaria", "Capítulo 1: Alba", "Capítulo 2: Niebla"], titles



def test_regression_txt_dialogue_is_not_a_chapter_name():
    path = TMP / "dialogo-apertura.txt"
    path.write_text("Capitulo 1\n—¿Donde estoy?\nMiro alrededor.", encoding="utf-8")
    book = convert.analyze(path)
    assert [(b.kind, b.html) for b in book.blocks] == [
        ("heading", "Capitulo 1"), ("p", "—¿Donde estoy?"), ("p", "Miro alrededor.")]


def test_regression_txt_numbered_acts():
    path = TMP / "actos.txt"
    path.write_text("Acto 1\n\nLa llegada.\n\nActo 2\n\nEl regreso.\n\nAct II\n\nActo seguido, miró.", encoding="utf-8")
    book = convert.analyze(path)
    assert [book.blocks[k].html for k in book.candidates] == ["Acto 1", "Acto 2", "Act II"]


def test_regression_glued_numbers_require_complete_tokens():
    from lnc.motor.convert import epub_render, pdf_headings, pdf_ocr, pdf_structure_rows, sections, text_input

    path = TMP / "tokens.txt"
    bad = ["Parte3D", "Capitulo4x", "Partido", "Extraño", "Actor", "Arcoíris", "Bookmark", "Capitulos"]
    path.write_text("\n\n".join([*bad, "Capítulo4", "Capítulo4: Nombre"]), encoding="utf-8")
    book = convert.analyze(path)
    assert [book.blocks[k].html for k in book.candidates] == ["Capítulo4", "Capítulo4: Nombre"]
    for word in bad:
        assert not convert.KEYWORDS.match(word) and convert.chapter_number(word) is None
        assert not pdf_headings.CHAPTER_LABEL.fullmatch(word) and not pdf_headings.NUMBERED_CHAPTER.match(word)
        assert not sections.CARD_TITLE.match(word) and not sections.is_subpart(word)
        assert not pdf_ocr.OCR_NUMBER.match(word) and not text_input._CHAPTER_LINE.match(word)
        assert not epub_render.CHAPTER_NUMBER.match(word + ": Nombre")
        assert convert.numbered(word) == word
    assert pdf_structure_rows.GLUED_CHAPTER.match("Capítulo 4Nombre")
    assert not pdf_structure_rows.GLUED_CHAPTER.match("Capítulo4Nombre")
    assert sections.is_subpart("Parte1")
    assert epub_render.CHAPTER_NUMBER.match("Capítulo4: Nombre").groups() == ("Capítulo4", "Nombre")


def test_regression_html_part_or_book_title_keeps_numbered_h2():
    for title in ("Parte 1", "Parte de mi vida", "Capitulo 1"):
        path = TMP / f"jerarquia-{title}.html"
        path.write_text(f"<h1>{title}</h1><h2>Capitulo 1</h2><p>Alba.</p><h2>Capitulo 2</h2><p>Fin.</p>",
                        encoding="utf-8")
        book = convert.analyze(path)
        assert book.candidates == ([0] if title == "Capitulo 1" else [0, 1, 3])


def test_regression_txt_indefinite_article_after_parte_is_not_chapter():
    from lnc.motor.convert import structure, text_input

    assert not text_input._is_txt_chapter("Parte una galleta en dos, ¿quieres?")
    assert not text_input._is_txt_chapter("Extra un poco de sal!")
    assert text_input._is_txt_chapter("Parte una")
    assert text_input._is_txt_chapter("Parte uno: El sendero")
    assert structure.chapter_number("Capítulo Un nuevo comienzo") == ("chapter", None)
    assert structure.chapter_number("Parte una") == ("part", 1.0)
    assert structure.chapter_number("Capítulo Treinta y Un") == ("chapter", 31.0)
    path = TMP / "parte-articulo.txt"
    path.write_text("Capítulo 1: Alba\n\nParte una galleta en dos, ¿quieres?\n\nSeguimos caminando.\n", encoding="utf-8")
    book = convert.analyze(path)
    assert [convert._plain(book.blocks[k]) for k in book.candidates] == ["Capítulo 1: Alba"]


def test_structure_html_preliminaries_and_parts():
    path = TMP / "preliminares.html"
    path.write_text("<h1>Créditos</h1><p>Autor</p><h1>Sinopsis</h1><p>Resumen</p>"
                    "<h2>Capítulo 1</h2><p>Alba.</p><h2>Capítulo 2</h2><p>Fin.</p>", encoding="utf-8")
    assert convert.analyze(path).candidates == [4, 6]
    path.write_text("<h1>Parte 1</h1><h2>Capítulo 1</h2><p>Alba.</p>"
                    "<h1>Parte 2</h1><h2>Capítulo 2</h2><p>Fin.</p>", encoding="utf-8")
    assert convert.analyze(path).candidates == [0, 1, 3, 4]


def test_structure_txt_dialogue_period_and_wrapped_prose():
    path = TMP / "frases.txt"
    path.write_text("—Capítulo 1: La puerta\n\nCapítulo 1: El fin.\n\nCapítulo 2\nEl cielo se oscureció y\n"
                    "la tarde llegó.", encoding="utf-8")
    book = convert.analyze(path)
    assert [b.html for b in book.blocks if b.kind == "heading"] == ["Capítulo 1: El fin.", "Capítulo 2"]
    assert "El cielo se oscureció y" in " ".join(b.html for b in book.blocks if b.kind == "p")

