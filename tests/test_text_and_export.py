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
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]

    out_docx = TMP / f"salida-{time_ns()}.docx"
    convert.write_docx(book, chapters, out_docx)
    reopened = convert.analyze(out_docx)
    assert reopened.title == "Mi Novela"
    assert any("cursiva" in convert._plain(b) for b in reopened.blocks)
    assert any(b.kind == "image" for b in reopened.blocks)

    out_md = TMP / f"salida-{time_ns()}.md"
    convert.write_text(book, chapters, out_md, markdown=True)
    md_text = out_md.read_text(encoding="utf-8")
    assert "title: Mi Novela" in md_text and "# Prólogo" in md_text and "*cursiva*" in md_text and "**negrita**" in md_text

    out_txt = TMP / f"salida-{time_ns()}.txt"
    convert.write_text(book, chapters, out_txt, markdown=False)
    txt = out_txt.read_text(encoding="utf-8")
    assert "Prólogo" in txt and "Párrafo con cursiva y negrita." in txt


def test_cli_convertir_lote_calidad_y_omnibus():
    import io
    import json
    from contextlib import redirect_stdout
    from lnc.motor import cli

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

    # Un lote en la misma carpeta no vuelve a convertir lo que sacó la vez anterior (tomo1.txt junto a tomo1.md)
    again = folder / "otra"
    again.mkdir()
    for name in ("tomo1.md", "tomo2.md"):
        (again / name).write_bytes((folder / name).read_bytes())
    assert cli.main(["lote", str(again), "--formato", "txt"]) == 0
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert cli.main(["lote", str(again), "--formato", "txt"]) == 0
    assert "tomo1.txt ->" not in buf.getvalue() and "tomo1.md -> tomo1.txt" in buf.getvalue(), buf.getvalue()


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
        assert convert._hunspell().lookup("chamba")
        assert not convert._hunspell().lookup("inexistente")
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


