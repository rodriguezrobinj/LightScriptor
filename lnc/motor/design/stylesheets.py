"""Hojas de estilo base, estilos de libro, títulos, índice, recuadros y separadores."""

import re

# Tipografía de libro impreso, común a todos los estilos: partición de palabras (el idioma ya va en
# cada página), sin sangría tras un título, separador o ilustración, y sin líneas sueltas.
BASE_CSS = """body { margin: 0 4%; line-height: 1.5; }
p { margin: 0 0 0.4em; orphans: 2; widows: 2; -webkit-hyphens: auto; hyphens: auto; overflow-wrap: break-word; word-wrap: break-word; }
h1, h2, h3, h4, h5, h6, li, blockquote { overflow-wrap: break-word; word-wrap: break-word; }
h1, h2 { -webkit-hyphens: none; hyphens: none; page-break-after: avoid; }
h1 .num, h1 .name { display: block; }
h2 { text-align: left; font-size: 1.15em; margin: 1.5em 0 1em; }  /* bajo un título centrado, se distingue de él */
p.brk { text-indent: 0; text-align: center; margin: 1em 0; white-space: nowrap; overflow: hidden; overflow-wrap: normal; word-wrap: normal; }
hr.brk { border: 0; border-top: 1px solid #999999; width: 33%; margin: 1.2em auto; }
div.brk-gap { height: 1.5em; }
div.brk-img { text-align: center; margin: 1em 0; }
div.brk-img img { height: 1.4em; }
svg.brk-icono { vertical-align: middle; max-width: 80%; }
h1 + p, h2 + p, p.brk + p, hr.brk + p, div.brk-gap + p, div.brk-img + p, div.img + p { text-indent: 0; }
div.img { text-align: center; margin: 0; page-break-before: always; page-break-after: always; }
div.img img { max-width: 100%; max-height: 95vh; }
body.pagina { margin: 0; padding: 0; }
div.img.img-left, div.img.img-left > p, div.img.img-left > div { text-align: left; }
div.img.img-center, span.img.img-center { display: block; text-align: center; text-indent: 0; }
div.img.img-center > img, span.img.img-center > img, span.img.img-center > svg { float: none; margin-left: auto; margin-right: auto; }
div.img.img-right, div.img.img-right > p, div.img.img-right > div { text-align: right; }
div.img.img-justify img { width: 100%; height: auto; max-height: none; }
h1.imagen { border: 0; padding: 0; text-align: center; background-color: transparent; }
h1.imagen img { max-width: 100%; }
h1.toc { text-align: center; }
ol.toc, ol.toc ol { list-style: none; margin: 0; }
ol.toc { padding: 0; }
ol.toc ol { padding-left: 1em; margin-left: 0.4em; border-left: 1px solid #999999; font-size: 0.9em; }  /* subtítulos colgados de su capítulo */
ol.toc li { margin: 0.35em 0; }
ol.toc a { text-decoration: none; color: inherit; }
ol.toc svg.brk-icono { vertical-align: -0.1em; max-width: 4em; }
p.credits { text-indent: 0; text-align: center; margin: 0.6em 0; }
p.center { text-indent: 0; text-align: center; }
p.right { text-indent: 0; text-align: right; }
small.sc { font-size: 1em; font-variant: small-caps; }
img.icono { height: 1em; vertical-align: -0.15em; }
div.marco { border: 3px double #777777; padding: 0.5em 0.9em; margin: 1em 0; font-family: sans-serif;
  font-size: 0.95em; overflow-wrap: break-word; word-wrap: break-word; }
div.marco p { text-indent: 0; margin: 0.3em 0; text-align: left; }
div.marco p.center { text-align: center; }
div.marco p.right { text-align: right; }
.lista { margin: 0.6em 0; padding-left: 1.8em; }
.lista li { text-indent: 0; margin: 0.2em 0; }
div.marco p.sub { padding-left: 1.3em; }
div.marco p.head { margin-top: 0.6em; }
div.marco.juego { border: 0; border-radius: 5px; background-color: #000000; box-shadow: 0 0 10px 1px #00219b;
  color: #ffffff; padding: 0.6em 1.2em; }
div.marco.juego { text-shadow: -1px 0 10px #004fff, -1px 0 6px #002775; }
div.marco.carta { border: 1px solid #b9a77f; border-radius: 3px; background-color: #fbf6e9; color: #3a3226;
  font-family: serif; font-style: italic; }
div.marco.nota { border: 0; border-left: 4px solid #8a8a8a; background-color: #f2f2f2; color: #333333;
  font-size: 0.85em; }
div.marco.cita { border: 0; border-top: 1px solid #999999; border-bottom: 1px solid #999999; font-family: serif;
  font-size: 1.1em; font-style: italic; }
div.marco.cita p { text-align: center; }
div.marco.simple { border: 1px solid #777777; }
div.marco.redondeado { border: 1px solid #777777; border-radius: 8px; }
div.marco.sin-borde { border: 0; box-shadow: none; }
table.tabla { width: 100%; table-layout: fixed; border-collapse: collapse; margin: 0.8em 0; }
table.tabla td, table.tabla th { border: 1px solid #888888; padding: 0.2em 0.4em; text-align: left;
  vertical-align: top; text-indent: 0; font-size: 0.95em; overflow-wrap: break-word; word-wrap: break-word; }
table.tabla th { background-color: rgba(128, 128, 128, 0.16); font-weight: bold; }
table.tabla.compacta td, table.tabla.compacta th { font-size: 0.85em; padding: 0.1em 0.25em; }
table.tabla.cebra tr.par td { background-color: rgba(128, 128, 128, 0.07); }
table.tabla.juego { background-color: #000000; color: #ffffff; }
table.tabla.juego td, table.tabla.juego th { border-color: #00219b; color: #ffffff; }
table.tabla.juego th { background-color: #001248; }
span.min { font-size: 0.8em; color: #777777; }
a.nref { font-size: 0.75em; vertical-align: super; line-height: 0; text-decoration: none; }
.nota { font-size: 0.85em; margin-top: 1.5em; }
.nota p { text-indent: 0; }
ol.notes { list-style: none; margin: 0; padding: 0; font-size: 0.9em; }
ol.notes li { margin: 0 0 0.8em; }
ol.notes p { text-indent: 0; }
ol.notes a { text-decoration: none; font-weight: bold; }
div.tp-img { text-align: center; margin: 0; page-break-after: always; }
div.tp-img img { max-width: 100%; max-height: 95vh; }
h1.tp-title { text-align: center; font-size: 1.6em; margin: 1.5em 0 0.3em; padding: 0; border: 0; background-color: transparent; }
h1.tp-title .tp-sub { display: block; font-size: 0.7em; font-weight: normal; margin-top: 0.3em; }
p.tp-vol { text-indent: 0; text-align: center; font-size: 1.15em; margin: 0 0 1.5em; }
div.tp-credits p { text-indent: 0; text-align: center; margin: 0.2em 0; }
div.tp-credits p.gap { margin-top: 1em; }
rt { font-size: 0.6em; }
div.logo { text-align: center; margin-top: 30%; }
div.logo img { width: 54%; }
/* Kindle: alto de línea mínimo y sin «no partir dentro», que deja páginas en blanco */
@media amzn-kf8 { h1, h2 { line-height: 1.2; page-break-inside: auto; } }
@media amzn-mobi { h1 { font-size: xx-large; } h2 { font-size: x-large; } }
"""
AFTER_BREAK = next(rule for rule in BASE_CSS.splitlines(keepends=True) if rule.startswith("h1 + p,"))


def indent_css(css, everywhere=False):
    """Sangría de los párrafos del libro: sin ella en ninguno, lo de siempre, o en todos con «Sangría en todos los
    párrafos» (como pide APA), también el primero tras un título, separador o ilustración. Centrados, recuadros,
    notas y tablas llevan clase propia y siguen sin ella; un párrafo con text-indent en su style conserva el suyo."""
    return css.replace(AFTER_BREAK, "") + f"p {{ text-indent: {'1.5em' if everywhere else '0'}; }}\n"


def indent_everywhere(css):
    return indent_css(css, True)


def paragraph_indent(css):
    """(text-indent de un párrafo normal, ¿el primero tras un título va sin él?) según css: la última regla de «p»
    que lo dice; así el editor dibuja también lo que se escriba a mano en el CSS del libro."""
    values = re.findall(r"(?:^|[},])\s*p\s*\{[^}]*?text-indent:\s*([^;}\s]+)", css, re.M)
    after = re.search(r"\bh1\s*\+\s*p\b[^{]*\{[^}]*text-indent:\s*0", css)
    return (values[-1] if values else "0"), bool(after)


# Lo que el editor escribe con clases propias (versalitas, recuadro, centrar, listas): un EPUB de entrada no trae sus
# reglas, y con su aspecto original el escritor fiel las añade solo si un texto cambiado las usa
MARKUP_CSS = "".join(rule.strip() + "\n" for rule in re.findall(r"[^{}]+\{[^}]*\}", BASE_CSS)
                     if re.match(r"\s*(?:p\.center|p\.right|small\.sc|img\.icono|div\.marco|div\.img\.img-|\.lista|table\.tabla)\b",
                                 rule))
MARKUP_CLASS = re.compile(r'class="(?:[^"]* )?(?:sc|center|right|marco|icono|lista|tabla|img-(?:left|center|right|justify))(?: [^"]*)?"')
STYLES = {  # nombre en la ventana -> CSS propio del estilo
    "Clásico": """body { font-family: serif; }
p { text-indent: 1.5em; text-align: justify; }
h1 { text-align: center; font-size: 1.4em; margin: 2em 0 1em; }
h1 .num { font-size: 0.7em; font-weight: normal; }
""",
    "Moderno": """body { font-family: sans-serif; }
p { text-indent: 0; text-align: left; margin-bottom: 0.8em; }
h1 { text-align: left; font-size: 1.3em; margin: 1.5em 0 1em; }
h1 .num { font-size: 0.65em; font-weight: normal; text-transform: uppercase; letter-spacing: 0.1em; color: #666666; }
""",
    "Novela ligera": """body { font-family: serif; }
p { text-indent: 1.5em; text-align: justify; }
h1 { text-align: center; font-size: 1.25em; margin: 12% 0 1.2em; padding-bottom: 0.5em; border-bottom: 1px solid #999999; }
h1 .num { font-size: 0.8em; font-weight: normal; font-variant: small-caps; letter-spacing: 0.15em; }
h1 .name { font-size: 1.2em; margin-top: 0.3em; }
h1 .name.long { font-size: 1em; }
p.brk { font-size: 1.2em; }
""",
    "Editorial": """body { font-family: serif; line-height: 1.6; }
p { text-indent: 1.3em; text-align: justify; margin: 0; }
h1 { text-align: center; font-size: 1.35em; margin: 15% 0 1.6em; font-weight: normal; }
h1 .num { font-size: 0.72em; font-style: italic; font-weight: normal; letter-spacing: 0.06em; color: #666666; }
h1 .name { font-size: 1.15em; margin-top: 0.35em; letter-spacing: 0.03em; }
h1 .name.long { font-size: 0.98em; }
""",
    "Novela web": """body { font-family: sans-serif; line-height: 1.55; }
p { text-indent: 0; text-align: left; margin: 0 0 0.9em; }
h1 { text-align: left; font-size: 1.3em; margin: 1.8em 0 1.2em; padding: 0.15em 0 0.15em 0.75em; border-left: 3px solid #777777; }
h1 .num { font-size: 0.68em; font-weight: normal; text-transform: uppercase; letter-spacing: 0.1em; color: #666666; }
h1 .name { font-size: 1.05em; margin-top: 0.2em; }
""",
    "Fantasía": """body { font-family: serif; line-height: 1.55; }
p { text-indent: 1.5em; text-align: justify; }
h1 { text-align: center; font-size: 1.25em; margin: 11% 0 1.4em; padding: 0.55em 0; border-top: 1px solid #999999; border-bottom: 1px solid #999999; }
h1 .num { font-size: 0.78em; font-weight: normal; font-variant: small-caps; letter-spacing: 0.16em; }
h1 .name { font-size: 1.2em; margin-top: 0.28em; }
h1 .name.long { font-size: 1em; }
p.brk { font-size: 1.15em; letter-spacing: 0.12em; }
""",
}
ORIGINAL = "Original"  # estilo de un EPUB de entrada (faithful): su CSS tal cual
# Estilos independientes para los títulos de capítulo (<h1>): «Según el estilo» deja el de STYLES[style].
# Cada variante fija borde, alineación, relleno, fondo y .num/.name para no heredar restos del estilo general.
TITLE_STYLES = {
    "Según el estilo": "",
    "Clásico": """h1 { text-align: center; font-size: 1.4em; font-weight: bold; margin: 2em 0 1em; padding: 0; border: 0; background-color: transparent; text-transform: none; letter-spacing: normal; }
h1 .num { font-size: 0.7em; font-weight: normal; font-style: normal; font-variant: normal; text-transform: none; letter-spacing: normal; color: inherit; }
h1 .name { font-size: 1em; margin-top: 0.15em; letter-spacing: normal; }
h1 .name.long { font-size: 0.9em; }
""",
    "Moderno": """h1 { text-align: left; font-size: 1.3em; font-weight: bold; margin: 1.5em 0 1em; padding: 0; border: 0; background-color: transparent; text-transform: none; letter-spacing: normal; }
h1 .num { font-size: 0.65em; font-weight: normal; font-style: normal; font-variant: normal; text-transform: uppercase; letter-spacing: 0.1em; color: #666666; }
h1 .name { font-size: 1em; margin-top: 0.2em; letter-spacing: normal; }
h1 .name.long { font-size: 0.92em; }
""",
    "Novela ligera": """h1 { text-align: center; font-size: 1.25em; font-weight: bold; margin: 12% 0 1.2em; padding: 0 0 0.5em; border: 0; border-bottom: 1px solid #999999; background-color: transparent; text-transform: none; letter-spacing: normal; }
h1 .num { font-size: 0.8em; font-weight: normal; font-style: normal; font-variant: small-caps; text-transform: none; letter-spacing: 0.15em; color: inherit; }
h1 .name { font-size: 1.2em; margin-top: 0.3em; letter-spacing: normal; }
h1 .name.long { font-size: 1em; }
""",
    "Editorial": """h1 { text-align: center; font-size: 1.35em; font-weight: normal; margin: 15% 0 1.6em; padding: 0; border: 0; background-color: transparent; text-transform: none; letter-spacing: 0.03em; }
h1 .num { font-size: 0.72em; font-weight: normal; font-style: italic; font-variant: normal; text-transform: none; letter-spacing: 0.06em; color: #666666; }
h1 .name { font-size: 1.15em; margin-top: 0.35em; letter-spacing: 0.03em; }
h1 .name.long { font-size: 0.98em; }
""",
    "Línea corta": """h1 { text-align: center; font-size: 1.3em; font-weight: bold; margin: 12% 0 1.3em; padding: 0; border: 0; background-color: transparent; text-transform: none; letter-spacing: normal; }
h1::after { content: ""; display: block; width: 32%; margin: 0.55em auto 0; border-bottom: 1px solid #888888; }
h1.imagen::after, h1.tp-title::after, h1.toc::after { content: none; }
h1 .num { font-size: 0.76em; font-weight: normal; font-style: normal; font-variant: small-caps; text-transform: none; letter-spacing: 0.14em; color: #666666; }
h1 .name { font-size: 1.12em; margin-top: 0.25em; letter-spacing: normal; }
h1 .name.long { font-size: 0.96em; }
""",
    "Doble línea": """h1 { text-align: center; font-size: 1.25em; font-weight: bold; margin: 10% 0 1.3em; padding: 0.55em 0; border: 0; border-top: 1px solid #999999; border-bottom: 1px solid #999999; background-color: transparent; text-transform: none; letter-spacing: normal; }
h1 .num { font-size: 0.75em; font-weight: normal; font-style: normal; font-variant: small-caps; text-transform: none; letter-spacing: 0.14em; color: inherit; }
h1 .name { font-size: 1.15em; margin-top: 0.25em; letter-spacing: normal; }
h1 .name.long { font-size: 0.95em; }
""",
    "Ornamentado": """h1 { text-align: center; font-size: 1.25em; font-weight: bold; margin: 11% 0 1.4em; padding: 0.5em 0 0.35em; border: 0; border-top: 1px solid #999999; border-bottom: 1px solid #999999; background-color: transparent; text-transform: none; letter-spacing: 0.03em; }
h1::after { content: "❖"; display: block; font-size: 0.7em; font-weight: normal; margin-top: 0.4em; color: #777777; }
h1.imagen::after, h1.tp-title::after, h1.toc::after { content: none; }
h1 .num { font-size: 0.78em; font-weight: normal; font-style: normal; font-variant: small-caps; text-transform: none; letter-spacing: 0.16em; color: inherit; }
h1 .name { font-size: 1.18em; margin-top: 0.25em; letter-spacing: 0.02em; }
h1 .name.long { font-size: 0.98em; }
""",
    "Barra lateral": """h1 { text-align: left; font-size: 1.3em; font-weight: bold; margin: 2em 0 1.1em; padding: 0.15em 0 0.15em 0.75em; border: 0; border-left: 3px solid #777777; background-color: transparent; text-transform: none; letter-spacing: normal; }
h1 .num { font-size: 0.7em; font-weight: normal; font-style: normal; font-variant: normal; text-transform: uppercase; letter-spacing: 0.1em; color: #666666; }
h1 .name { font-size: 1.05em; margin-top: 0.2em; letter-spacing: normal; }
h1 .name.long { font-size: 0.92em; }
""",
    "Recuadro": """h1 { text-align: center; font-size: 1.25em; font-weight: bold; margin: 10% 0 1.4em; padding: 0.65em 1em; border: 1px solid #888888; background-color: transparent; text-transform: none; letter-spacing: 0.02em; }
h1 .num { font-size: 0.75em; font-weight: normal; font-style: normal; font-variant: small-caps; text-transform: none; letter-spacing: 0.14em; color: #666666; }
h1 .name { font-size: 1.12em; margin-top: 0.25em; letter-spacing: normal; }
h1 .name.long { font-size: 0.95em; }
""",
    "Recuadro doble": """h1 { text-align: center; font-size: 1.25em; font-weight: bold; margin: 10% 0 1.4em; padding: 0.65em 1em; border: 3px double #777777; background-color: transparent; text-transform: none; letter-spacing: 0.03em; }
h1 .num { font-size: 0.75em; font-weight: normal; font-style: normal; font-variant: small-caps; text-transform: none; letter-spacing: 0.15em; color: inherit; }
h1 .name { font-size: 1.15em; margin-top: 0.25em; letter-spacing: normal; }
h1 .name.long { font-size: 0.95em; }
""",
    "Cinta": """h1 { text-align: center; font-size: 1.25em; font-weight: bold; margin: 10% 0 1.4em; padding: 0.7em 0.9em; border: 0; border-top: 1px solid #888888; border-bottom: 1px solid #888888; background-color: rgba(128, 128, 128, 0.12); text-transform: none; letter-spacing: 0.02em; }
h1 .num { font-size: 0.74em; font-weight: normal; font-style: normal; font-variant: small-caps; text-transform: none; letter-spacing: 0.14em; color: inherit; }
h1 .name { font-size: 1.12em; margin-top: 0.25em; letter-spacing: normal; }
h1 .name.long { font-size: 0.95em; }
""",
    "Derecha": """h1 { text-align: right; font-size: 1.3em; font-weight: bold; margin: 10% 0 1.3em; padding: 0 0 0.45em; border: 0; border-bottom: 1px solid #999999; background-color: transparent; text-transform: none; letter-spacing: normal; }
h1 .num { font-size: 0.68em; font-weight: normal; font-style: normal; font-variant: normal; text-transform: uppercase; letter-spacing: 0.12em; color: #666666; }
h1 .name { font-size: 1.08em; margin-top: 0.2em; letter-spacing: normal; }
h1 .name.long { font-size: 0.94em; }
""",
    "Minimalista": """h1 { text-align: center; font-size: 1.15em; font-weight: bold; margin: 1.6em 0 1em; padding: 0; border: 0; background-color: transparent; text-transform: uppercase; letter-spacing: 0.08em; }
h1 .num { font-size: 0.75em; font-weight: normal; font-style: normal; font-variant: normal; text-transform: uppercase; letter-spacing: 0.16em; color: #666666; }
h1 .name { font-size: 1em; margin-top: 0.25em; text-transform: none; letter-spacing: normal; }
h1 .name.long { font-size: 0.92em; }
""",
}
TITLE_STYLE_CHOICES = list(TITLE_STYLES)
# Estilos de la página «Contenido» (contents.xhtml): «Clásico» mantiene las reglas de BASE_CSS.
TOC_STYLES = {
    "Clásico": "",
    "Novela ligera": """h1.toc { text-align: center; font-size: 1.3em; margin: 10% 0 1.2em; padding: 0 0 0.45em; border: 0; border-bottom: 1px solid #999999; background-color: transparent; letter-spacing: 0.08em; text-transform: none; }
ol.toc { text-align: center; }
ol.toc li { margin: 0.55em 0; }
ol.toc ol { padding-left: 0; margin: 0.25em 0 0.4em; border-left: 0; font-size: 0.88em; font-style: italic; }
ol.toc ol li { margin: 0.25em 0; }
""",
    "Editorial": """h1.toc { text-align: center; font-size: 1.25em; font-weight: normal; margin: 12% 0 1.4em; padding: 0.45em 0; border: 0; border-top: 1px solid #999999; border-bottom: 1px solid #999999; background-color: transparent; font-variant: small-caps; letter-spacing: 0.14em; text-transform: none; }
ol.toc > li { margin: 0.6em 0; font-weight: bold; }
ol.toc ol { padding-left: 1.2em; margin: 0.25em 0 0.3em; border-left: 0; font-size: 0.9em; font-weight: normal; font-style: italic; }
ol.toc ol li { margin: 0.22em 0; }
""",
    "Con líneas": """h1.toc { text-align: left; font-size: 1.3em; margin: 1.5em 0 1em; padding: 0 0 0.35em; border: 0; border-bottom: 2px solid #777777; background-color: transparent; text-transform: none; letter-spacing: normal; }
ol.toc > li { margin: 0; padding: 0.45em 0; border-bottom: 1px solid #cccccc; }
ol.toc ol { margin-top: 0.35em; padding-left: 1em; margin-left: 0.4em; border-left: 1px solid #bbbbbb; font-size: 0.9em; }
ol.toc ol li { margin: 0.2em 0; padding: 0; border-bottom: 0; }
""",
    "Numerado": """h1.toc { text-align: left; font-size: 1.3em; margin: 1.5em 0 1em; padding: 0 0 0.3em; border: 0; border-bottom: 1px solid #999999; background-color: transparent; text-transform: none; letter-spacing: normal; }
ol.toc { list-style: decimal; padding-left: 1.8em; }
ol.toc > li { margin: 0.45em 0; }
ol.toc ol { list-style: none; padding-left: 1em; margin: 0.2em 0 0.25em; border-left: 0; font-size: 0.9em; color: #555555; }
ol.toc ol li { margin: 0.18em 0; }
""",
    "Tarjetas": """h1.toc { text-align: left; font-size: 1.3em; margin: 1.4em 0 1em; padding: 0; border: 0; background-color: transparent; text-transform: none; letter-spacing: normal; }
ol.toc > li { margin: 0.5em 0; padding: 0.45em 0.7em; border-left: 3px solid #888888; background-color: rgba(128, 128, 128, 0.08); }
ol.toc ol { padding-left: 1em; margin: 0.3em 0 0; border-left: 0; font-size: 0.9em; }
ol.toc ol li { margin: 0.18em 0; padding: 0; background-color: transparent; }
""",
    "Minimalista": """h1.toc { text-align: left; font-size: 1.2em; font-weight: normal; margin: 1.5em 0 1.2em; padding: 0; border: 0; background-color: transparent; font-variant: small-caps; letter-spacing: 0.12em; text-transform: none; }
ol.toc > li { margin: 0.55em 0; }
ol.toc ol { padding-left: 1.2em; margin: 0.2em 0; border-left: 0; font-size: 0.88em; color: #666666; }
ol.toc ol li { margin: 0.18em 0; }
""",
    "Compacto": """h1.toc { text-align: left; font-size: 1.2em; margin: 1.2em 0 0.8em; padding: 0; border: 0; background-color: transparent; text-transform: uppercase; letter-spacing: 0.08em; }
ol.toc li { margin: 0.2em 0; font-size: 0.95em; }
ol.toc ol { padding-left: 1.1em; margin-left: 0; border-left: 0; font-size: 0.88em; color: #555555; }
""",
}
TOC_STYLE_CHOICES = list(TOC_STYLES)
TOC_TITLE_CHOICES = ["Contenido", "Índice", "Tabla de contenido", "Contenidos"]
TOC_NAV_CHOICES = ["Igual que la página", "Solo capítulos", "Capítulos y subtítulos"]
TOC_ALIGN_CHOICES = ["Según el diseño", "Izquierda", "Centrado"]
TOC_SUB_LAYOUT_CHOICES = ["Según el diseño", "Lista sangrada", "Con raya (—)", "Con viñeta (•)", "En línea (·)"]
TOC_SUB_STYLE_CHOICES = ["Según el diseño", "Normal", "Cursiva", "Tenue (gris)", "Cursiva y tenue"]
TOC_READING_FORMATS = ["Junto al título", "Entre paréntesis", "Alineado a la derecha"]
_TOC_CENTERED_STYLES = {"Clásico", "Novela ligera", "Editorial"}


def toc_css(toc_style="Clásico", heading_align="Según el diseño", sub_layout="Según el diseño",
            sub_style="Según el diseño", reading_format="Junto al título", reading_total=False):
    """Reglas CSS de la página «Contenido»: parte del diseño elegido y aplica solo los ajustes distintos al diseño."""
    css = TOC_STYLES.get(toc_style, "")
    if reading_total:
        align = ("left" if heading_align == "Izquierda"
                 else "center" if heading_align == "Centrado"
                 else "center" if toc_style in _TOC_CENTERED_STYLES else "left")
        css += f"p.toc-total {{ text-indent: 0; text-align: {align}; font-size: 0.85em; color: #777777; margin: -0.6em 0 1.2em; }}\n"
    if heading_align == "Izquierda":
        css += "h1.toc { text-align: left; }\n"
    elif heading_align == "Centrado":
        css += "h1.toc { text-align: center; }\n"
    if sub_layout == "Lista sangrada":
        css += ("ol.toc ol { list-style: none; padding-left: 1.3em; margin-left: 0; border-left: 0; text-align: left; }\n"
                "ol.toc ol li { display: list-item; margin: 0.2em 0; }\n")
    elif sub_layout in ("Con raya (—)", "Con viñeta (•)"):
        css += ("ol.toc ol { list-style: none; padding-left: 1.1em; margin-left: 0; border-left: 0; text-align: left; }\n"
                "ol.toc ol li { display: list-item; margin: 0.2em 0; }\n"
                "span.toc-mark { color: #777777; }\n")
    elif sub_layout == "En línea (·)":
        pad = "0" if toc_style == "Novela ligera" else "1em"
        css += (f"ol.toc ol {{ list-style: none; padding-left: {pad}; margin: 0.25em 0 0.35em; border-left: 0; }}\n"
                "ol.toc ol li { display: inline; margin: 0; padding: 0; border: 0; }\n"
                "span.toc-sep { color: #777777; }\n")
    if sub_style == "Normal":
        css += "ol.toc ol { font-style: normal; font-weight: normal; color: inherit; }\n"
    elif sub_style == "Cursiva":
        css += "ol.toc ol { font-style: italic; font-weight: normal; color: inherit; }\n"
    elif sub_style == "Tenue (gris)":
        css += "ol.toc ol { font-style: normal; font-weight: normal; color: #666666; }\n"
    elif sub_style == "Cursiva y tenue":
        css += "ol.toc ol { font-style: italic; font-weight: normal; color: #666666; }\n"
    if reading_format == "Alineado a la derecha":
        css += ("ol.toc > li { clear: both; }\n"
                "span.min-right { float: right; margin-left: 0.8em; }\n"
                "ol.toc ol { clear: both; }\n")
    return css


SEPARATORS = {"Novela ligera": "❖", "Editorial": "⁂", "Novela web": "✦", "Fantasía": "◆ ◆ ◆"}  # separador de escena; el resto usa "* * *"
# En la ventana, desplegable "Separador"; editable: un texto que no es de la lista se usa tal cual (_separator)
# «Icono del original»: el adorno dibujado, como silueta SVG del color del texto; «Icono propio»: una imagen elegida
SEPARATOR_CHOICES = ["Según el estilo", "Icono del original", "Imagen del original", "Icono propio", "* * *", "❖", "✦",
                     "✦  ✦  ✦", "⁂", "◆ ◆ ◆", "◇  ◆  ◇", "— ❖ —", "※ ・ ※ ・ ※", "• • •", "❦", "~", "— — —", "Línea",
                     "Espacio en blanco"]


def separator_choice(choice):
    """La opción de separador de una revisión o unos ajustes de antes: «Original del PDF» (el adorno como imagen, con
    su fondo blanco) es ahora «Icono del original», que deja igual los de texto; la imagen tal cual es «Imagen del
    original»."""
    return "Icono del original" if choice == "Original del PDF" else choice


SEPARATOR_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def separator_color_value(color):
    """Color CSS válido (#rrggbb en minúsculas) para los separadores, o '' (automático, del color del texto)."""
    text = str(color or "").strip()
    return text.lower() if SEPARATOR_COLOR.fullmatch(text) else ""


def separator_color_css(color):
    """Reglas CSS para colorear los separadores de escena (símbolos, iconos SVG y línea), o '' si es automático."""
    value = separator_color_value(color)
    if not value:
        return ""
    # !important y los hijos: el «※» del PDF trae su <span style="color: …"> (Kuro no Senki 2), que ganaba al elegido
    return f"p.brk, p.brk * {{ color: {value} !important; }}\nhr.brk {{ border-top-color: {value}; }}\n"


BOX_STYLES = {"Sencillo": "",
              # Ventanas de opciones de los juegos (Date A Live): fondo negro, brillo azul y letra blanca
              "Pantalla de juego": """div.marco { border: 0; border-radius: 5px; background-color: #000000;
  box-shadow: 0 0 10px 1px #00219b; color: #ffffff; padding: 0.6em 1.2em; }
div.marco { text-shadow: -1px 0 10px #004fff, -1px 0 6px #002775; }
"""}
