"""Pruebas del motor de diseño (lnc/motor/design): parser CSS, temas, paquetes .lnstyle, compilador, auditor y Qt."""

from dataclasses import replace
import io
import json
from pathlib import Path
import subprocess
import sys
from time import time_ns
import zipfile

from PIL import Image, ImageDraw

from lnc.motor import convert, design
from tests.helpers import JPEG, faithful_chapters, make_novel, sigil_epub, styled_book

TMP = None
REPO = Path(__file__).resolve().parent.parent

_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _sample_traced_svg():
    """Genera un icono SVG real mediante convert.trace_svg para probar safe_icon y paquetes ZIP."""
    img = Image.new("RGB", (64, 24), "white")
    draw = ImageDraw.Draw(img)
    draw.polygon([(32, 2), (46, 12), (32, 22), (18, 12)], fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    svg = convert.trace_svg(buf.getvalue())
    assert svg.startswith("<svg "), svg
    return svg


def _assert_theme_error(fn, *args, contains="", **kwargs):
    try:
        fn(*args, **kwargs)
    except design.ThemeError as exc:
        if contains:
            assert contains in str(exc), f"Esperaba {contains!r} en {str(exc)!r}"
        return
    raise AssertionError(f"Se esperaba ThemeError en {fn.__name__}")


def test_design_cssrules_parser_and_colors():
    """Parser CSS tolera comentarios, cadenas con llaves/;, @media anidado, @font-face y CSS roto; WCAG exacto."""
    css = """
    /* comentario con { } ; */
    @font-face { font-family: "Demo"; src: url("fonts/a.ttf"); }
    h1::after { content: "a; b } c"; color: #ff0000 !important; }
    @media screen {
      @media (min-width: 400px) {
        p.x { color: rgba(10, 20, 30, 0.5); }
      }
    }
    """
    rules = design.parse(css)
    assert rules[0].selectors == ("@font-face",)
    assert rules[1].selectors == ("h1::after",)
    assert rules[1].decls == [("content", '"a; b } c"', False), ("color", "#ff0000", True)]
    assert rules[2].selectors == ("p.x",) and "screen" in rules[2].media and "400px" in rules[2].media

    # CSS roto nunca lanza
    for broken in ("", "p { color: red", "}}} p { ;;; :", "/* sin cierre", 'a { content: "sin cierre'):
        assert isinstance(design.parse(broken), list)

    assert design.parse_color("#abc") == (170, 187, 204, 1.0)
    assert design.parse_color("#112233") == (17, 34, 51, 1.0)
    assert design.parse_color("#11223380")[:3] == (17, 34, 51)
    assert design.parse_color("rgba(10, 20, 30, 0.25)") == (10, 20, 30, 0.25)
    assert design.parse_color("black") == (0, 0, 0, 1.0)
    assert design.parse_color("white") == (255, 255, 255, 1.0)
    for ignored in ("inherit", "transparent", "currentColor", "none", "invalido"):
        assert design.parse_color(ignored) is None

    assert abs(design.contrast((0, 0, 0), (255, 255, 255)) - 21.0) < 0.01
    for preset_name, style in design.NAMED_STYLE_PRESETS.items():
        col = design.parse_color(style["props"]["color"])
        assert design.contrast(col, (255, 255, 255)) >= 4.5, preset_name
        assert design.contrast(col, (0, 0, 0)) >= 3.0, preset_name


def test_design_reexports_and_template_options():
    """epub_render y convert.templates re-exportan los mismos objetos; line_height/paragraph_gap neutros no cambian CSS."""
    from lnc.motor.convert import epub_render, templates
    from lnc.motor.design import stylesheets, template

    assert epub_render.BASE_CSS is stylesheets.BASE_CSS
    assert epub_render.STYLES is stylesheets.STYLES
    assert epub_render.TITLE_STYLES is stylesheets.TITLE_STYLES
    assert epub_render.TOC_STYLES is stylesheets.TOC_STYLES
    assert epub_render.BOX_STYLES is stylesheets.BOX_STYLES
    assert templates.CHOICES is template.CHOICES
    assert templates.GALLERY is design.GALLERY
    assert design.GALLERY["Minimalista"]["template"]["color"] == "#595959"

    assert design.template_css({}) == ""
    assert design.template_css({"line_height": "Según el estilo", "paragraph_gap": "Según el estilo"}) == ""
    assert "body { line-height: 1.75; }" in design.template_css({"line_height": "Amplio"})
    assert "p { margin-bottom: 0.8em; }" in design.template_css({"paragraph_gap": "Medio"})


def test_design_roundtrip_gallery_options_and_packages():
    """Ida y vuelta tema <-> options <-> .lnstyle (JSON y ZIP) para toda GALLERY, con estilos con nombre e icono."""
    svg = _sample_traced_svg()
    assert design.safe_icon(svg) == svg

    for name in design.GALLERY:
        theme = design.gallery_theme(name, with_styles=True)
        opts = design.theme_to_options(theme)
        rebuilt = design.theme_from_options(
            opts,
            name=theme.meta.name,
            description=theme.meta.description,
            author=theme.meta.author,
        )
        assert rebuilt == theme, name
        assert design.theme_to_options(rebuilt) == opts, name

        # Paquete JSON (sin icono ni muestra)
        json_path = TMP / f"tema-{name}.lnstyle"
        design.export_theme(theme, json_path)
        assert not zipfile.is_zipfile(json_path)
        imported = design.import_theme(json_path)
        assert imported.theme == theme and imported.preview == b"" and imported.missing_fonts == []

        # Paquete ZIP (con icono SVG de trace_svg y muestra PNG)
        with_icon = replace(theme, blocks=replace(theme.blocks, separator="Icono propio", separator_icon=svg))
        zip_path = TMP / f"tema-{name}-zip.lnstyle"
        design.export_theme(with_icon, zip_path, preview=_PNG_1X1)
        assert zipfile.is_zipfile(zip_path)
        with zipfile.ZipFile(zip_path) as z:
            assert set(z.namelist()) == {"tema.json", "separador.svg", "muestra.png"}
        imported_zip = design.import_theme(zip_path)
        assert imported_zip.theme == with_icon and imported_zip.preview == _PNG_1X1


def test_design_rejects_malicious_and_invalid_inputs():
    """Rechaza JSON roto, versión futura, clave desconocida, inyección CSS, SVG hostil y ZIP con rutas o binarios."""
    base = design.theme_to_dict(design.gallery_theme("Clásica", with_styles=True))

    # Versión futura y clave desconocida
    future = {**base, "meta": {**base["meta"], "version": 2}}
    _assert_theme_error(design.theme_from_dict, future, contains="más nueva de LightScriptor")
    _assert_theme_error(design.theme_from_dict, {**base, "extra": 1})
    _assert_theme_error(design.theme_from_dict, {**base, "typography": {**base["typography"], "body_font_file": "C:/x.ttf"}})

    # Inyección CSS en color, fuente y estilo con nombre
    _assert_theme_error(design.theme_from_dict, {**base, "chapter_heading": {**base["chapter_heading"], "accent_color": "#000; } body { color: red"}})
    _assert_theme_error(design.theme_from_dict, {**base, "typography": {**base["typography"], "body_font": 'Foo"; body { color: red } /*'}})
    _assert_theme_error(design.theme_from_dict, {**base, "named_styles": [{"id": "est-mal", "name": "Malo", "props": {"color": "red; background:url(x)"}}]})
    _assert_theme_error(design.theme_from_dict, {**base, "named_styles": [{"id": "est-ok", "name": "Duplicado", "props": {}}, {"id": "est-ok", "name": "Dup2", "props": {}}]})
    _assert_theme_error(design.theme_from_dict, {**base, "named_styles": [{"id": f"est-s{i}", "name": f"S{i}", "props": {}} for i in range(201)]})

    # SVG hostil (script, onload, ENTITY)
    for bad_svg in (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><script>alert(1)</script></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" onload="alert(1)"><path d="M0 0L1 1Z"/></svg>',
        '<!DOCTYPE svg [<!ENTITY xxe "boom">]><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0L1 1Z"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path onclick="x()" d="M0 0L1 1Z"/></svg>',
    ):
        _assert_theme_error(design.safe_icon, bad_svg)

    # Lo que la app no sabría usar después (prólogo) y texto que no se puede guardar en UTF-8
    good = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0L1 1Z"/></svg>'
    assert design.safe_icon(good) == good
    for bad_svg in ('<?xml version="1.0"?>' + good, good.replace("<path", "<!-- x --><path"), good.replace("M0", "\ud800")):
        _assert_theme_error(design.safe_icon, bad_svg)
    _assert_theme_error(design.theme_from_dict, {**base, "meta": {**base["meta"], "name": "\ud800"}})

    # JSON roto, NaN, claves duplicadas y UTF-8 inválido
    for fname, content in (
        ("roto.lnstyle", b"{no es json"),
        ("nan.lnstyle", b'{"meta": {"version": NaN}}'),
        ("dup.lnstyle", b'{"base_style": "Cl\xc3\xa1sico", "base_style": "Moderno"}'),
        ("utf8.lnstyle", b"\xff\xfe\x00"),
    ):
        p = TMP / fname
        p.write_bytes(content)
        _assert_theme_error(design.import_theme, p)

    # ZIP con ../x, .exe o .ttf
    good_json = json.dumps(base).encode("utf-8")
    for fname, extra_entry in (
        ("traversal.lnstyle", "../x"),
        ("exe.lnstyle", "malo.exe"),
        ("font.lnstyle", "fuente.ttf"),
    ):
        p = TMP / fname
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("tema.json", good_json)
            z.writestr(extra_entry, b"datos")
        _assert_theme_error(design.import_theme, p)

    # Métodos que se expanden enteros en memoria (bomba), y un deflate dañado
    for method in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
        p = TMP / f"metodo-{method}.lnstyle"
        with zipfile.ZipFile(p, "w", method) as z:
            z.writestr("tema.json", good_json)
        _assert_theme_error(design.import_theme, p, contains="Compresión no permitida")
    p = TMP / "danado.lnstyle"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("tema.json", good_json)
    raw = bytearray(p.read_bytes())
    raw[45:60] = b"\xff" * 15
    p.write_bytes(raw)
    _assert_theme_error(design.import_theme, p)


def test_design_never_looks_at_network_fonts():
    """Una revisión ajena con la letra en una ruta de red: ni la ventana ni el tema la consultan (Windows se conecta)."""
    from unittest.mock import patch

    from lnc.sesion.fields import FIELD_DEFAULTS, clean_fields

    unc = r"\\servidor\letras\x.ttf"
    raw = {**FIELD_DEFAULTS, "font": "x.ttf", "font_file": unc, "heading_font": "Archivo propio", "heading_font_file": unc}
    with patch.object(Path, "is_file", autospec=True, side_effect=lambda p: "servidor" in str(p) and 1 / 0):
        fields = clean_fields(raw)[0]
        assert fields["heading_font_file"] == "" and fields["font_file"] == ""
        theme = design.theme_from_options(raw)
    assert (theme.typography.body_font, theme.typography.heading_font) == ("Del lector", "La del texto")


def test_design_missing_fonts_and_no_local_paths_exported():
    """missing_fonts detecta familias ausentes (también en el modelo importado) y export_theme nunca escribe rutas locales."""
    fake_font = TMP / "mi_fuente_local.ttf"
    fake_font.write_bytes((convert.FONT_DIR / "eaglelake.ttf").read_bytes())
    theme = design.DesignTheme(
        typography=design.Typography(
            body_font="FuenteInexistente999",
            heading_font="TituloFantasma888",
            body_font_file=str(fake_font),
            heading_font_file=str(fake_font),
        ),
        named_styles=({"id": "est-x", "name": "X", "props": {"font_family": "OtraAusente777"}},),
        reference={
            "p": {"family": "ModeloTexto666", "size": 11},
            "header": {"text": "Título", "family": "Literata", "runs": [{"n": 3, "family": "BandaFantasma555"}, {"n": 3}]},
        },
    )
    # Sin rutas locales al exportar
    out = TMP / "sin-rutas.lnstyle"
    design.export_theme(theme, out)
    raw_text = out.read_text(encoding="utf-8")
    assert "mi_fuente_local.ttf" not in raw_text and "body_font_file" not in raw_text and "heading_font_file" not in raw_text
    imported = design.import_theme(out)
    assert imported.missing_fonts == ["FuenteInexistente999", "TituloFantasma888", "OtraAusente777", "ModeloTexto666", "BandaFantasma555"]


def test_design_reference_images_pack_as_zip_and_stay_compatible():
    """Las imágenes de un modelo importado van como PNG dentro del ZIP del .lnstyle; un .lnstyle antiguo con base64 sigue
    abriéndose y los paquetes con entradas no permitidas o dañadas se rechazan."""
    import base64

    buf = io.BytesIO()
    Image.new("RGB", (2, 2), "navy").save(buf, "PNG")
    png_bytes = buf.getvalue()
    png_b64 = base64.b64encode(png_bytes).decode("ascii")
    ref = {
        "page": {"image": png_b64},
        "header": {"text": "Serie", "image": png_b64, "image_align": "left"},
        "ornament": {"image": png_b64},
    }
    theme = design.DesignTheme(reference=ref)
    out = TMP / "modelo-con-imagenes.lnstyle"
    design.export_theme(theme, out)
    assert zipfile.is_zipfile(out), "con imágenes de referencia debe empaquetarse en ZIP"
    with zipfile.ZipFile(out) as z:
        assert set(z.namelist()) == {"tema.json", "ref/page.png", "ref/header.png", "ref/ornament.png"}
        assert png_b64 not in z.read("tema.json").decode("utf-8")
    assert design.import_theme(out).theme.reference == ref

    # Compatibilidad con .lnstyle antiguo en JSON plano con base64 incrustado
    legacy = TMP / "modelo-antiguo.lnstyle"
    legacy.write_text(json.dumps(design.theme_to_dict(theme)), encoding="utf-8")
    assert design.import_theme(legacy).theme.reference == ref

    # Entrada ref/ desconocida o que no es PNG: rechazada
    for bad_name, bad_bytes in (("ref/desconocido.png", png_bytes), ("ref/page.png", b"no-es-png")):
        bad = TMP / f"malo-{bad_name.replace('/', '_')}.lnstyle"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("tema.json", json.dumps(design.theme_to_dict(design.DesignTheme(reference={"page": {}}))).encode("utf-8"))
            z.writestr(bad_name, bad_bytes)
        _assert_theme_error(design.import_theme, bad)

    # export_theme rechaza paquetes que pasarían del tope en vez de escribir un archivo que no se puede reabrir
    too_big = TMP / "enorme.lnstyle"
    big_preview = png_bytes + b"\x00" * (design.packages.MAX_PACKAGE_BYTES - len(png_bytes))
    _assert_theme_error(design.export_theme, theme, too_big, preview=big_preview)
    assert not too_big.exists()


def test_design_compile_css_matches_write_epub_style_css():
    """compile_css(theme, target) coincide byte a byte con OEBPS/style.css de write_epub."""
    book = styled_book()
    chapters = [(0, "Capítulo 3: La Guarida"), (4, "Epílogo")]
    cases = [
        (design.gallery_theme("Clásica", with_styles=True), "epub3"),
        (design.gallery_theme("Pantalla de juego", with_styles=True), "kindle"),
        (design.gallery_theme("Pergamino", with_styles=False), "epub2"),
        (replace(
            design.gallery_theme("Moderna", with_styles=True),
            base_style="Fantasía",
            typography=replace(design.gallery_theme("Moderna").typography, indent_all=True, line_height="Amplio", paragraph_gap="Medio"),
            blocks=replace(design.gallery_theme("Moderna").blocks, separator_color="#556677"),
        ), "kobo"),
    ]
    for idx, (theme, target) in enumerate(cases):
        opts = design.theme_to_options(theme)
        book.named_styles = opts["named_styles"]
        out = TMP / f"match-{idx}-{target}.epub"
        ep_font = opts["font"] if opts["font"] in convert.FONTS else ""
        ep_hf = opts["heading_font"] if opts["heading_font"] in convert.HEADING_FONTS else ""
        convert.write_epub(
            book, chapters, out,
            style=opts["style"], title_style=opts["title_style"],
            font=ep_font, heading_font=ep_hf,
            indent_all=opts["indent_all"], hyphenate=opts["hyphenate"],
            box_style=opts["box_style"], separator=opts["separator"],
            separator_color=opts["separator_color"], separator_icon=opts["separator_icon"],
            toc_style=opts["toc_style"], toc_heading_align=opts["toc_heading_align"],
            toc_sub_layout=opts["toc_sub_layout"], toc_sub_style=opts["toc_sub_style"],
            toc_reading_format=opts["toc_reading_format"],
            template=opts["template"], target=target, subset_fonts=False,
        )
        with zipfile.ZipFile(out) as z:
            written_css = z.read("OEBPS/style.css").decode("utf-8")
        compiled = design.compile_css(theme, target=target)
        assert compiled == written_css, f"Diferencia en caso {idx} ({target})"


def test_design_degrade_by_target_idempotent_and_deterministic():
    """degrade adapta sombras, rgba y capitulares según target, deja epub3 intacto y es idempotente/determinista."""
    sample = (
        "div.marco.juego { border: 0; border-radius: 5px; background-color: #000000; "
        "box-shadow: 0 0 10px 1px #00219b; color: #ffffff; text-shadow: -1px 0 6px #004fff; }\n"
        "h1 + p::first-letter { float: left; font-size: 3.1em; line-height: 0.85; margin: 0.06em 0.04em 0 0; }\n"
        "table.tabla th { background-color: rgba(128, 128, 128, 0.16); }\n"
        "p.oscuro { color: #111111; }\n"
        "div.panel { background-color: #eeeeee; }\n"
        "div.sombra { box-shadow: 0 0 4px rgba(0,0,0,.6), 0 0 8px red; }\n"
        "div.rgb { box-shadow: rgb(10, 20, 30) 0 0 2px; }\n"
    )
    assert design.degrade(sample, "epub3") == sample
    assert design.degrade(sample, "preview") == sample.replace("rgba(128, 128, 128, 0.16)", "#ebebeb").replace(
        "rgba(0,0,0,.6)", "#666666")

    kindle = design.degrade(sample, "kindle")
    assert "box-shadow" not in kindle and "text-shadow" not in kindle
    assert "border: 1px solid #00219b" in kindle
    assert "border-radius" not in kindle
    assert "float:" not in kindle and "font-size: 1.6em" in kindle
    assert "rgba(128, 128, 128, 0.16)" in kindle  # Kindle conserva rgba
    assert "#111111" not in kindle
    assert "color: #1a1a1a" in kindle

    epub2 = design.degrade(sample, "epub2")
    assert "rgba(" not in epub2 and "::first-letter" not in epub2 and ":first-letter" in epub2
    assert "box-shadow" not in epub2 and "border: 1px solid #00219b" in epub2
    assert "div.sombra { border: 1px solid #666666; }" in epub2
    assert "div.rgb { border: 1px solid rgb(10, 20, 30); }" in epub2

    kobo = design.degrade(sample, "kobo")
    assert "h1 + p::first-letter" in kobo and "float: left" in kobo

    # Una regla compartida: el que tiene fondo conserva su color; el otro toma el del lector
    shared = "p.aviso { background-color: #000000; }\np.aviso, p.normal { color: #ffffff; margin: 0; }\n"
    once = design.degrade(shared, "kindle")
    assert design.degrade(once, "kindle") == once
    assert "p.aviso, p.normal { margin: 0; }\np.aviso { color: #ffffff; }" in once, once

    # Una capitular en la misma regla que otros: solo ella pierde su flotación; decía «img { font-size: 1.6em; }»
    mixed = ("h1 { margin: 0; }\np::first-letter, img, a[title=\"x, y\"] { float: left !important; margin: 3em; color: red; }\n"
             "@media print { p.b:first-letter, img.b { float: right; } }\nimg { margin: 1em; }\n")
    for target, colons in (("kindle", "::"), ("epub2", ":"), ("ade", ":")):
        once = design.degrade(mixed, target)
        assert once == (f"h1 {{ margin: 0; }}\np{colons}first-letter {{ color: red; font-size: 1.6em; }}\n"
                        'img, a[title="x, y"] { float: left !important; margin: 3em; color: red; }\n'
                        "@media print { p.b:first-letter { font-size: 1.6em; }\nimg.b { float: right; } }\n"
                        "img { margin: 1em; }\n"), once
        assert design.degrade(once, target) == once
    assert design.degrade(mixed, "kobo") == design.degrade(mixed, "epub3") == mixed

    # rgba() dentro de un texto, un comentario, una ruta o el nombre de otra función no es un color
    literal = ('p::before { content: "rgba(0, 0, 0, 0.5)"; color: rgba(0, 0, 0, 0.5); }\n'
               "/* rgba(0, 0, 0, 0.5) */ div { background: url(rgba(0,0,0,.5).png) rgba(0,0,0,.5); --x: rgba(0,0,0,.5); "
               "width: mi-rgba(0,0,0,.5); box-shadow: 0 0 rgba(var(--x), .5), 0 0 1px rgba(0,0,0,.5); }\n")
    for target in ("epub2", "preview"):
        once = design.degrade(literal, target)
        assert once.count("rgba(0, 0, 0, 0.5)") == 2 and "url(rgba(0,0,0,.5).png) #808080; --x: #808080" in once, once
        assert "color: #808080" in once and "mi-rgba(0,0,0,.5)" in once and design.degrade(once, target) == once, once
    assert "0 0 rgba(var(--x), .5), 0 0 1px #808080" in design.degrade(literal, "preview")
    told = design.check_reader_compatibility(design.degrade(literal, "epub2"), "Lector antiguo (EPUB 2)")
    assert not [w for w in told if w.rule == "rgba"], told

    # Determinismo e idempotencia en todos los destinos
    for target in design.TARGETS:
        once = design.degrade(sample, target)
        twice = design.degrade(once, target)
        assert once == twice, f"No idempotente en {target}"
        assert once == design.degrade(sample, target), f"No determinista en {target}"


def test_design_compat_auditor_and_zero_warnings_on_gallery():
    """El auditor detecta color sin fondo, fondo sin color, sombras, XHTML > 300 KB y da 0 avisos en toda GALLERY."""
    bad_css = (
        "p.malo { color: #111111; }\n"
        "div.sin-color { background-color: #f0f0f0; }\n"
        "div.sombra { box-shadow: 0 0 8px #00219b; }\n"
    )
    w_kindle = design.check_reader_compatibility(bad_css, profile="Kindle")
    rules_k = {w.rule for w in w_kindle}
    assert {"oscuro-texto", "oscuro-fondo", "sombra"}.issubset(rules_k), rules_k

    w_ade = design.check_reader_compatibility(bad_css, profile="Lector antiguo (EPUB 2)")
    assert {"oscuro-texto", "oscuro-fondo", "sombra"}.issubset({w.rule for w in w_ade})

    # XHTML > 300 KB
    big_epub = TMP / "grande.epub"
    with zipfile.ZipFile(big_epub, "w") as z:
        z.writestr("OEBPS/style.css", "body { line-height: 1.5; }\n")
        z.writestr("OEBPS/cap1.xhtml", "x" * (310 * 1024))
    w_big = design.check_reader_compatibility(big_epub, profile="Lector antiguo (EPUB 2)")
    assert any(w.rule == "xhtml-grande" and w.severity == "Grave" for w in w_big), w_big
    w_big_k = design.check_reader_compatibility(big_epub, profile="Kindle")
    assert any(w.rule == "xhtml-grande" and w.severity == "Revisar" for w in w_big_k), w_big_k

    # Colisión clase-repetida (lnc/estilo.css y overrides frente a origin)
    col_epub = TMP / "colision.epub"
    with zipfile.ZipFile(col_epub, "w") as z:
        z.writestr("OEBPS/Styles/a.css", ".est-nota { color: #2b6cb0; }\n.caja { font-style: italic; }\n")
        z.writestr("OEBPS/Styles/b.css", ".caja { font-style: normal; }\n")
        z.writestr("OEBPS/lnc/estilo.css", "p.est-nota, .est-nota { color: #8b5a2b; }\n")
    w_col = design.check_reader_compatibility(
        col_epub, profile="Personalizado",
        overrides={"OEBPS/Styles/a.css": ".est-nota { color: #2b6cb0; }\n.caja { font-style: oblique; }\n"},
        origin=col_epub,
    )
    assert any(w.rule == "clase-repetida" and ".est-nota" in w.message for w in w_col), w_col
    assert any(w.rule == "clase-repetida" and ".caja" in w.message for w in w_col), w_col

    # CERO avisos en cada GALLERY compilada para el target de cada perfil de OUTPUT_PROFILES + Personalizado
    profiles = list(convert.OUTPUT_PROFILES) + ["Personalizado"]
    for preset in design.GALLERY:
        for with_styles in (False, True):
            theme = design.gallery_theme(preset, with_styles=with_styles)
            for profile in profiles:
                prof_opts = convert.OUTPUT_PROFILES.get(profile, {})
                target = design.target_for(profile, prof_opts.get("epub2", False), prof_opts.get("kepub", False))
                css = design.compile_css(theme, target=target)
                warnings = design.check_reader_compatibility(css, profile=profile)
                assert warnings == [], f"{preset} (styles={with_styles}) / {profile} ({target}): {warnings}"


def test_design_faithful_preserves_original_css_bytes_on_kindle():
    """En modo fiel (EPUB de entrada), el CSS original sale con los mismos bytes incluso con perfil Kindle."""
    src = sigil_epub(TMP / "fiel-kindle.epub")
    with zipfile.ZipFile(src) as z:
        orig_css_bytes = z.read("OEBPS/Styles/style.css")
    book = convert.analyze(src)
    out = TMP / "fiel-kindle-out.epub"
    convert.write_epub(
        book, faithful_chapters(book), out,
        style=convert.ORIGINAL, box_style="Pantalla de juego", target="kindle",
    )
    with zipfile.ZipFile(out) as z:
        assert z.read("OEBPS/Styles/style.css") == orig_css_bytes
        app_css = z.read("OEBPS/lnc/estilo.css").decode("utf-8")
        assert "box-shadow" not in app_css and "border: 1px solid #00219b" in app_css


def test_design_qt_model_parity_and_heading_style():
    """Paridad exacta qt_heading_spec == heading_spec_from_css(compile_css) y book_heading_style == parse_heading_css."""
    from lnc.editor.editor import heading_style
    from lnc.qt import qtk

    qtk.app()

    # Paridad para todas las STYLES x TITLE_STYLES y todas las GALLERY
    for base_style in design.STYLES:
        for title_style in design.TITLE_STYLES:
            theme = design.DesignTheme(
                base_style=base_style,
                chapter_heading=design.ChapterHeading(title_style=title_style),
            )
            direct = design.qt_heading_spec(theme)
            parsed = design.heading_spec_from_css(design.compile_css(theme))
            assert direct == parsed, f"{base_style} / {title_style}"

    for preset in design.GALLERY:
        theme = design.gallery_theme(preset, with_styles=True)
        assert design.qt_heading_spec(theme) == design.heading_spec_from_css(design.compile_css(theme)), preset
        p_specs = design.qt_paragraph_specs(theme)
        assert "p" in p_specs and all(s["id"] in p_specs for s in theme.named_styles)

    comma = design.qt_model._parse_raw_families('"Mi letra, fina", serif')
    assert comma == ["Mi letra, fina", "serif"]

    # Paridad book_heading_style (sin css_override, vía directa) == parse_heading_css (vía CSS)
    for preset_name, preset in design.GALLERY.items():
        direct_qt = heading_style.book_heading_style(
            style="Clásico", font=preset["font"], heading_font=preset["heading_font"],
            template=preset["template"],
        )
        # Misma llamada con css_override vacío-comentado fuerza la vía parse_heading_css
        via_css_qt = heading_style.book_heading_style(
            style="Clásico", font=preset["font"], heading_font=preset["heading_font"],
            template=preset["template"], css_override="/* paridad */\n",
        )
        assert direct_qt == via_css_qt, preset_name


def test_design_clean_process_imports_and_no_qt():
    """Cada paquete del motor se importa limpio en un proceso aparte sin ciclos ni PySide6 en design."""
    running = {}
    for mod in ("lnc.motor.convert", "lnc.motor.design", "lnc.motor.faithful", "lnc.motor.quality"):
        code = (
            f"import {mod}, sys\n"
            "qt = [m for m in sys.modules if m.startswith(('PySide6', 'shiboken6'))]\n"
            "assert not qt, qt\n"
        )
        running[mod] = subprocess.Popen([sys.executable, "-c", code], cwd=REPO, stderr=subprocess.PIPE, text=True)
    for mod, proc in running.items():
        error = proc.communicate()[1]
        assert proc.returncode == 0, f"{mod}: {error}"


def _designer(window):
    """El diálogo sin Chromium, sobre un libro con su PDF en TMP."""
    from unittest.mock import patch

    from lnc.editor import webview
    window.pdf = TMP / f"tema-{time_ns()}.pdf"
    window.pdf.write_bytes(make_novel().read_bytes())
    window.show_book(convert.Book("Libro", "", JPEG, [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                      convert.Block("p", 1, "Primer párrafo.")], [0]))
    with patch.object(webview, "available", return_value=False):
        return window.design_template()


def test_window_theme_export_and_import_carries_the_whole_design():
    """Exportar guarda plantilla, letras, estilo, separador y estilos con nombre; importarlo en otro libro no lo toca
    hasta Aplicar, y Ctrl+Z devuelve los estilos con nombre de antes."""
    import json
    from unittest.mock import patch

    from lnc.ventana import app, template_designer
    from tests.helpers import visible_window

    path = TMP / f"tema-{time_ns()}.lnstyle"
    root, window = visible_window()
    try:
        dlg = _designer(window)
        window.style_var.set("Moderno")
        window.separator_var.set("⁂")
        window.toc_style_var.set("Tarjetas")
        window.book.named_styles = [design.NAMED_STYLE_PRESETS["Sistema"]]
        dlg.load_gallery(dlg.gallery_cards["Misterio"][2])
        dlg.set("line_height", "Amplio")
        with (patch.object(template_designer.messagebox, "askyesnocancel", return_value=True),
              patch.object(template_designer.messagebox, "showinfo"),
              patch.object(template_designer.filedialog, "asksaveasfilename", return_value=str(path.with_suffix("")))):
            dlg.export_theme()
        dlg.cancel()
        assert path.is_file()

        dlg = _designer(window)
        window.style_var.set("Clásico")
        window.separator_var.set("Según el estilo")
        window.toc_style_var.set("Clásico")
        with (patch.object(template_designer.filedialog, "askopenfilename", return_value=str(path)),
              patch.object(template_designer.messagebox, "askyesno", return_value=True)):
            dlg.import_theme()
        assert dlg.note.isVisibleTo(dlg.win) and dlg.state["line_height"] == "Amplio"
        assert window.style_var.get() == "Clásico" and window.book.named_styles == []
        dlg.accept()
        saved = json.loads(app._review_path(window.pdf).read_text(encoding="utf-8"))
        assert (saved["style"], saved["separator"], saved["toc_style"]) == ("Moderno", "⁂", "Tarjetas"), saved
        assert saved["template"] == {**convert.GALLERY["Misterio"]["template"], "line_height": "Amplio"}
        assert saved["font"] == convert.GALLERY["Misterio"]["font"]
        assert [s["id"] for s in saved["named_styles"]] == ["est-sistema"]
        window.undo()
        assert window.book.named_styles == []
    finally:
        window.close()


def test_window_theme_import_rejects_a_bad_file_and_warns_of_missing_fonts():
    """Un .lnstyle roto se explica y no cambia nada; uno con una letra que no está avisa y usa la del lector."""
    from unittest.mock import patch

    from lnc.ventana import template_designer
    from tests.helpers import visible_window

    bad, absent = TMP / f"roto-{time_ns()}.lnstyle", TMP / f"letra-{time_ns()}.lnstyle"
    bad.write_text("{no es json", encoding="utf-8")
    raw = design.theme_to_dict(design.gallery_theme("Clásica"))
    raw["typography"]["body_font"] = "Letra Que No Existe"
    design.export_theme(design.theme_from_dict(raw), absent)
    root, window = visible_window()
    try:
        dlg = _designer(window)
        before = dict(dlg.state)
        with (patch.object(template_designer.filedialog, "askopenfilename", side_effect=[str(bad), str(absent)]),
              patch.object(template_designer.messagebox, "showerror") as error,
              patch.object(template_designer.messagebox, "showwarning") as warning):
            dlg.import_theme()
            assert error.call_count == 1 and dlg.state == before and not dlg.extra
            dlg.import_theme()
        assert "Letra Que No Existe" in warning.call_args.args[1]
        assert dlg.state["font"] == "Del lector" and dlg.state["ornament"] == "❧"
        dlg.cancel()
    finally:
        window.close()


def test_window_designer_keeps_the_font_of_a_file():
    """Aplicar una plantilla no quita la letra de un archivo elegida con «Otra…»."""
    from tests.helpers import visible_window

    font = TMP / "Mi letra.ttf"
    font.write_bytes((convert.FONT_DIR / "bitter-400-normal.ttf").read_bytes())
    root, window = visible_window()
    try:
        _designer(window).cancel()
        window.font_file_var.set(str(font))
        window.show_font(font.name)
        window.font_var.set(font.name)
        dlg = window.design_template()
        dlg.set("size", "Grande")
        assert dlg.options()["font"] == str(font)
        dlg.accept()
        assert (window.font_var.get(), window.font_file_var.get()) == (font.name, str(font))
    finally:
        window.close()


def test_window_compat_panel_follows_design_and_profile():
    """«Compatibilidad»: el brillo de «Pantalla de juego» no va en el Kindle (la app lo adapta), y un título casi
    negro avisa del modo oscuro; un diseño limpio, sin avisos."""
    from tests.helpers import visible_window

    root, window = visible_window()
    try:
        dlg = _designer(window)
        dlg.load_gallery(dlg.gallery_cards["Pantalla de juego"][2])
        dlg.profile_box.setCurrentText("Kindle")
        dlg.check_compat()
        assert "Kindle" in dlg.compat.toPlainText() and "La app lo adapta" in dlg.compat.toPlainText()
        assert dlg.options()["target"] == "kindle"  # la muestra, como saldrá en ese lector
        dlg.profile_box.setCurrentText("Personalizado")
        dlg.check_compat()
        assert dlg.compat.toPlainText().startswith("Sin avisos"), dlg.compat.toPlainText()
        dlg.set("color", "#111111")
        dlg.check_compat()
        assert "modo oscuro" in dlg.compat.toPlainText() and "La app lo adapta" not in dlg.compat.toPlainText()
        dlg.cancel()
    finally:
        window.close()


def test_window_compat_panel_reads_the_sheets_of_an_input_epub():
    """En un EPUB de entrada sus hojas salen tal cual: «Compatibilidad» también las mira, sin decir que las adapta. Con
    «Estilo de la aplicación» ya no salen: ni avisa de ellas ni deja fuera el estilo de un tema importado."""
    from unittest.mock import patch

    from lnc.editor import webview
    from lnc.sesion.review import _series_path
    from lnc.ventana import app, template_designer
    from tests.helpers import visible_window

    tema = TMP / f"tema-{time_ns()}.lnstyle"
    design.export_theme(design.gallery_theme("Clásica"), tema)
    folder = TMP / f"hojas-{time_ns()}"  # aparte: su revisión la heredarían los demás libros de la serie
    folder.mkdir()
    src = sigil_epub(folder / "hojas.epub")
    book = convert.analyze(src)
    book.css_overrides = {"OEBPS/Styles/style.css": "p.negro { color: #000000; }"}
    root, window = visible_window()
    series_store = _series_path()
    try:
        window.pdf = src
        window.show_book(book)
        with patch.object(webview, "available", return_value=False):
            dlg = window.design_template()
        dlg.check_compat()
        assert "p.negro" in dlg.compat.toPlainText() and "La app lo adapta" not in dlg.compat.toPlainText()
        dlg.profile_box.setCurrentText("Lector antiguo (EPUB 2)")
        dlg.check_compat()
        assert "p.negro" not in dlg.compat.toPlainText()  # ahí el libro se rehace sin esas hojas
        dlg.cancel()
        styled = []
        for chosen in (app.EPUB_STYLE_ORIGINAL, app.EPUB_STYLE_APP):
            window.epub_style_var.set(chosen)
            with (patch.object(webview, "available", return_value=False),
                  patch.object(template_designer.filedialog, "askopenfilename", return_value=str(tema)),
                  patch.object(template_designer.messagebox, "askyesno", return_value=False)):
                dlg = window.design_template()
                dlg.check_compat()
                warned = "p.negro" in dlg.compat.toPlainText()
                dlg.import_theme()
            styled.append((warned, "style" in dlg.extra))
            dlg.cancel()
        assert styled == [(True, False), (False, True)], styled
    finally:
        window.close()
        series_store.unlink(missing_ok=True)  # la heredarían las pruebas sin ventana


def test_cli_profiles_adapt_the_css():
    """convertir --perfil kindle adapta el CSS como la ventana."""
    from unittest.mock import patch

    from lnc.sesion import cli

    seen = {}
    for name in cli.PROFILES:
        with (patch.object(convert, "write_epub", side_effect=lambda *a, **k: seen.update({name: k["target"]})),
              patch.object(convert, "check_epub", return_value=[])):
            cli._convert_one(make_novel(), out=TMP / f"perfil-{name}.epub", profile=name)
    assert seen == {"movil": "apple", "tinta": "kobo", "tablet": "apple", "kindle": "kindle", "kobo": "kobo",
                    "antiguo": "epub2"}, seen


def test_cli_explicit_epub_format_overrides_profile_flags():
    """El perfil del lector ajusta el CSS sin cambiar el formato que pidió la orden."""
    from lnc.sesion import cli

    for fmt, profile, flags in (("epub", "kobo", (False, False)), ("epub2", "kobo", (True, False)),
                                ("kepub", "antiguo", (False, True)), ("pdf", "kobo", (False, False)),
                                (None, "kobo", (False, True))):
        options = cli._options({"_breaks": []}, fmt, profile)
        assert (options["epub2"], options["kepub"]) == flags, (fmt, profile, options)


def test_window_gallery_offers_its_named_styles():
    """La casilla de la galería añade los estilos sugeridos sin cambiar uno que el libro ya tenga."""
    from tests.helpers import visible_window

    root, window = visible_window()
    try:
        dlg = _designer(window)
        first = design.gallery_theme("Clásica", with_styles=True).named_styles
        own = {**first[0], "name": "El mío", "props": {"bold": True}}
        window.book.named_styles = [own]
        dlg.load_gallery(dlg.gallery_cards["Clásica"][2])
        assert dlg.styles() == [own]
        dlg.suggest.setChecked(True)
        assert dlg.styles() == [own, first[1]]
        dlg.accept()
        assert window.book.named_styles == [own, first[1]]
    finally:
        window.close()


def test_window_result_dialog_folds_serious_compat_warnings():
    """«EPUB listo» solo habla de compatibilidad cuando hay algo grave, plegado como «Accesibilidad»."""
    from PySide6.QtWidgets import QLabel, QPlainTextEdit

    from tests.helpers import visible_window

    root, window = visible_window()
    try:
        _designer(window).cancel()
        for template, count in (({}, 0), ({"color": "#111111"}, 1)):
            out = TMP / f"listo-{time_ns()}.epub"
            convert.write_epub(window.book, [(0, "Capítulo 1: Uno")], out, template=template)
            window.result_dialog(str(out))
            texts = [w.text() for w in window.result_window.findChildren(QLabel)]
            assert sum(t.startswith("Compatibilidad:") for t in texts) == count, texts
            lists = [w for w in window.result_window.findChildren(QPlainTextEdit) if "modo oscuro" in w.toPlainText()]
            assert len(lists) == count and all(w.isHidden() for w in lists)
            window.result_window.close()
    finally:
        window.close()
