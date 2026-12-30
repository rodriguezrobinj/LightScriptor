"""EPUB y Word: lo que sale es válido y completo, un EPUB de entrada sin tocar conserva cada recurso, un cambio de una palabra solo
cambia esa palabra y un archivo roto se explica sin tocar lo que ya había."""
import html
import io
import json
import os
import re
import subprocess
import zipfile
import xml.etree.ElementTree as ET

from PIL import Image

from benchmarks.core import family
from benchmarks.evaluation.metrics import visible
from benchmarks.generators import books
from benchmarks.generators.text import Prose

XHTML = '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es"><head><title>{}</title>{}</head>\n<body>{}</body></html>\n'
STYLE = '<link rel="stylesheet" type="text/css" href="../css/libro.css"/>'
CONTAINER = ('<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
             '<rootfile full-path="{}" media-type="application/oebps-package+xml"/></rootfiles></container>')


def jpeg(color, size=(120, 180)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


def pack(files, first="mimetype"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip")
        for name, data in files.items():
            z.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)  # sin la hora: el mismo caso, los mismos bytes
    return out.getvalue()


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data) if isinstance(data, bytes) else data) as z:
        return {n: z.read(n) for n in z.namelist() if n != "mimetype"}


def source(case, version=3, chapters=3, extra="", spine="", meta="", more=None):
    """(archivos de un EPUB hecho a mano con todo lo corriente, párrafos visibles). extra: HTML raro para el capítulo 1; more:
    {nombre: (datos, tipo)} de otros recursos."""
    prose = Prose(case.rng)
    files, texts = {"META-INF/container.xml": CONTAINER.format("OPS/libro.opf")}, []
    items = [("css", "css/libro.css", "text/css"), ("cubierta", "img/cubierta.jpg", "image/jpeg"), ("lamina", "img/lámina 1.jpg", "image/jpeg")]
    files["OPS/css/libro.css"] = "p { text-indent: 1.2em; margin: 0 }\n.sin { text-indent: 0 }\n/* comentario del autor */\n"
    files["OPS/img/cubierta.jpg"], files["OPS/img/lámina 1.jpg"] = jpeg("teal"), jpeg("purple")
    for c in range(1, chapters + 1):
        lines = prose.story(5)
        texts += lines
        body = [f'<h1 id="t{c}">Capítulo {c}: {prose.title()}</h1>']
        for n, text in enumerate(lines):
            text = html.escape(text, quote=False)
            if n == 1:
                text = f'<em class="énfasis">{text}</em>'
            if n == 2:
                text += f'<a epub:type="noteref" href="notas.xhtml#n{c}" id="r{c}"><sup>{c}</sup></a>' if version == 3 else f'<a href="notas.xhtml#n{c}" id="r{c}"><sup>{c}</sup></a>'
            body.append(f'<p{" class=\"sin\"" if not n else ""}>{text}</p>')
        if c == 1:
            body.append(extra)
        body.append('<p class="sin"><img src="../img/l%C3%A1mina%201.jpg" alt="Una lámina"/></p>')
        files[f"OPS/texto/cap{c}.xhtml"] = XHTML.format(f"Capítulo {c}", STYLE, "\n".join(body))
        items.append((f"cap{c}", f"texto/cap{c}.xhtml", "application/xhtml+xml"))
    notes = "".join(f'<li id="n{c}"><p><a href="cap{c}.xhtml#r{c}">{c}</a> Nota número {c} del traductor.</p></li>' for c in range(1, chapters + 1))
    files["OPS/texto/notas.xhtml"] = XHTML.format("Notas", STYLE, f"<h1>Notas</h1><ol>{notes}</ol>")
    items.append(("notas", "texto/notas.xhtml", "application/xhtml+xml"))
    for name, (data, kind) in (more or {}).items():
        files[f"OPS/{name}"] = data
        items.append((re.sub(r"\W", "_", name), name, kind))
    points = [(f"Capítulo {c}", f"texto/cap{c}.xhtml") for c in range(1, chapters + 1)]
    if version == 3:
        files["OPS/nav.xhtml"] = XHTML.format("Índice", "", '<nav epub:type="toc"><ol>' + "".join(f'<li><a href="{h}">{t}</a></li>' for t, h in points) + "</ol></nav>")
    else:
        files["OPS/toc.ncx"] = ('<?xml version="1.0" encoding="utf-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head/><docTitle><text>L</text></docTitle><navMap>'
                                + "".join(f'<navPoint id="p{n}" playOrder="{n}"><navLabel><text>{t}</text></navLabel><content src="{h}"/></navPoint>' for n, (t, h) in enumerate(points, 1)) + "</navMap></ncx>")
    manifest = "".join(f'<item id="{i}" href="{html.escape(h).replace(" ", "%20").replace("á", "%C3%A1")}" media-type="{k}"/>' for i, h, k in items)
    manifest += '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>' if version == 3 else '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
    order = "".join(f'<itemref idref="{i}"/>' for i, _, k in items if k == "application/xhtml+xml")
    files["OPS/libro.opf"] = (
        f'<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="{version}.0" unique-identifier="uid"><metadata '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf"><dc:identifier id="uid">urn:uuid:7d1e0c3a-1111-4222-8333-0123456789ab</dc:identifier>'
        '<dc:title>El libro de prueba</dc:title><dc:language>es</dc:language><dc:creator>Autora Inventada</dc:creator>'
        + ('<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>' if version == 3 else "") + f'<meta name="cover" content="cubierta"/>{meta}</metadata>'
        f'<manifest>{manifest}</manifest><spine{"" if version == 3 else " toc=\"ncx\""}{spine}>{order}</spine></package>')
    return {n: d.encode("utf-8") if isinstance(d, str) else d for n, d in files.items()}, texts


def read(case, data, name="entrada.epub"):
    from lnc.motor import convert
    path = case.dir / name
    path.write_bytes(data)
    case.keep(name, data)
    return case.engine(convert.analyze, path)


NOTE = re.compile(r'\[Nota:.*?\]|<span class="nota">.*?</span>')


def write(case, book, name="salida.epub", **options):
    """Lo escribe como la ventana: un EPUB de entrada sin tocar el diseño sale con el suyo."""
    from lnc.motor import convert
    if getattr(book, "origin", "") and not options.get("rebuild_epub"):
        options = {"style": convert.ORIGINAL, "contents": False, **options}
    out = case.dir / name
    rows = [(k, book.blocks[k].title or visible(book.blocks[k].html)) for k in book.candidates]
    case.engine(convert.write_epub, book, rows, out, **options)
    case.keep(name, out.read_bytes())
    return out


def squash(text):
    return re.sub(r"\s+", "", text)


def content(files):
    """Lo que se lee del EPUB entero, sin espacios."""
    return squash(" ".join(visible(re.sub(r"(?s)<head\b.*?</head>", "", d.decode("utf-8", "replace"))) for n, d in files.items()
                           if n.endswith(("xhtml", "html", "htm"))))


def _verdict(jar, path):
    ran = subprocess.run(["java", "-jar", jar, str(path), "--json", "-", "--quiet"], capture_output=True, timeout=100)
    found = json.loads(ran.stdout[ran.stdout.index(b"{"):])["messages"]
    return [f"{m['ID']}: {m['message']} ({m['locations'][0]['path'] if m['locations'] else ''})" for m in found if m["severity"] in ("ERROR", "FATAL")]


def official(case, path, before=None):
    """EPUBCheck, el validador del W3C, si LNC_EPUBCHECK dice dónde está su .jar: unos 3 s por libro. before: el EPUB de entrada
    de un guardado sin cambios; sus errores siguen ahí a propósito, y solo cuentan los nuevos."""
    jar = os.environ.get("LNC_EPUBCHECK")
    if not jar:
        return
    bad = _verdict(jar, path)
    if bad and before:
        known = set(_verdict(jar, before))
        bad = [m for m in bad if m not in known]
    case.count("EPUBCheck sin errores", not bad, 1)
    case.check("EPUBCheck sin errores", not bad, "", bad[:4])


def valid(case, path, before=None):
    from lnc.motor import convert
    problems = [str(p) for p in convert.check_epub(path)]
    case.count("EPUB válido", not problems, 1)
    case.check("check_epub sin problemas", not problems, "", problems[:4])
    official(case, path, before)
    for name, data in unpack(path).items():
        if name.endswith((".xhtml", ".opf", ".ncx", ".svg", ".xml")):
            try:
                ET.fromstring(data)
            except ET.ParseError as e:
                case.check(f"{name}: XML bien formado", False, "", e, critical=True)


@family("epub", "escribir", "media")
def writing(case):
    """Un libro propio con combinaciones de opciones: válido, con todo su texto, sus notas y sus ilustraciones."""
    from lnc.motor import convert
    book, rows = books.book(case.rng, chapters=case.pick("capítulos", (1, 3, 8)), paragraphs=5)
    case.content(*[b.html for b in book.blocks])
    options = {k: case.rng.random() < 0.4 for k in ("typography", "credits", "gray", "trim", "epub2", "reading", "hyphenate", "endnotes", "indent_all",
                                                    "whole_words", "full_page", "shrink")}
    options["kepub"] = not options["epub2"] and case.rng.random() < 0.2
    options["contents"] = case.rng.random() < 0.8
    options["style"] = case.rng.choice([s for s in convert.STYLES if s != getattr(convert, "ORIGINAL", None)])
    options["target"] = case.rng.choice(("epub3", "kindle", "kobo")) if "kindle" in getattr(__import__("lnc.motor.design", fromlist=["x"]), "TARGETS", ()) else "epub3"
    case.apply("opciones", ", ".join(k for k, v in options.items() if v is True) + f" · {options['style']}")
    out = case.dir / ("libro.kepub.epub" if options["kepub"] else "libro.epub")
    case.engine(convert.write_epub, book, rows, out, **options)
    case.keep("libro.epub", out.read_bytes())
    valid(case, out)
    files = unpack(out)
    text = content(files).replace("\xad", "")
    if not options["typography"]:
        gone = [t for b in book.blocks if b.kind == "p" for t in [squash(visible(NOTE.sub("", b.html)))] if t not in text]
        case.check("no falta ningún párrafo", not gone, "", gone[:3], critical=True)
    case.check("no falta ninguna nota", text.count("deltraductor") >= len(rows), len(rows), text.count("deltraductor"), critical=True)
    pictures = sum(b.kind == "image" for b in book.blocks)
    shown = sum(len(re.findall(rb"<(?:img|image)\b", d)) for n, d in files.items() if n.endswith("xhtml"))
    case.check("ninguna ilustración de menos", shown >= pictures, pictures, shown, critical=True)


RARE = {
    "nada raro": "", "SVG": '<div><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text x="1" y="5">Rótulo</text></svg></div>',
    "MathML": '<p>La masa: <math xmlns="http://www.w3.org/1998/Math/MathML"><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></math>.</p>',
    "tablas anidadas": "<table><tr><td>Uno<table><tr><td>Dentro</td></tr></table></td><td rowspan=\"2\">Dos</td></tr><tr><td>Tres</td></tr></table>",
    "ruby": "<p><ruby>橘<rt>たちばな</rt></ruby> llegó tarde.</p>", "comentarios": "<!-- no tocar --><p>Tras el comentario.</p><!-- fin -->",
    "listas": "<ul><li>Uno<ul><li>Dos</li></ul></li><li><p>Tres</p></li></ul>", "texto suelto": "<div>Texto sin párrafo<br/>en dos líneas</div>",
    "entidades": "<p>Tom &amp; Jerry &lt;3 &#x2014; a&#160;b &quot;ñ&quot;</p>", "pre": "<pre>  uno\n    dos</pre>", "definiciones": "<dl><dt>Maná</dt><dd>Energía</dd></dl>",
    "audio": '<p>Oye: <audio src="../img/nada.mp3" controls="controls">sin audio</audio></p>', "oculto": '<p hidden="hidden">Secreto</p><p style="display:none">Otro</p>',
    "figura": '<figure><img src="../img/cubierta.jpg" alt="x"/><figcaption>Pie de la figura</figcaption></figure>',
    "dir": '<p dir="rtl" xml:lang="ar">مرحبا</p>', "span vacío": '<p><span id="ancla"></span>Con ancla <span></span>dentro.</p>',
    "cdata": "<p><![CDATA[Dentro de <cdata> & más]]></p>"}


@family("epub", "fiel-sin-tocar", "difícil")
def untouched(case):
    """Un EPUB 2 o 3 con contenido raro que no se edita: cada recurso sale igual, byte a byte, salvo el paquete y el índice."""
    version = case.cycle("versión", (3, 2))
    what = case.rng.choice(sorted(RARE)) if case.n >= 2 * len(RARE) else tuple(RARE)[case.n % len(RARE)]
    case.apply("contenido", what)
    more = {"font/letra.woff2": (b"wOF2" + case.rng.randbytes(300), "font/woff2"), "js/nada.js": (b"/* nada */", "application/javascript")} if version == 3 else {}
    files, texts = source(case, version, extra=RARE[what], more=more)
    data = pack(files)
    case.content(data)
    book = read(case, data)
    after = unpack(write(case, book, epub2=False))
    lost = [n for n in files if n not in after]
    case.check("no falta ningún archivo", not lost, "", lost, critical=True)
    changed = [n for n, d in files.items() if after.get(n, d) != d and not n.endswith((".opf", "nav.xhtml", ".ncx"))]
    case.count("recursos iguales", len(files) - len(changed) - len(lost), len(files))
    case.check("ningún recurso cambia", not changed, "", [(n, _difference(files[n], after[n])) for n in changed[:3]], critical=True)
    valid(case, case.dir / "salida.epub", before=case.dir / "entrada.epub")


def _difference(a, b):
    a, b = a.decode("utf-8", "replace"), b.decode("utf-8", "replace")
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return a[max(0, n - 30):n + 50] + " → " + b[max(0, n - 30):n + 50]


@family("epub", "fiel-una-palabra", "difícil")
def one_word(case):
    """Editar una palabra cambia esa palabra: ni otro archivo, ni otra parte del suyo."""
    files, _ = source(case, case.cycle("versión", (3, 2)), extra=RARE[case.rng.choice(sorted(RARE))])
    data = pack(files)
    book = read(case, data)
    spots = [n for n, b in enumerate(book.blocks) if b.kind == "p" and len(re.findall(r"(?<![<\w/&=\"])[a-záéíóú]{5,}(?![\w>;=])", b.html)) > 1]
    spot = case.rng.choice(spots)
    old = case.rng.choice(re.findall(r"(?<![<\w/&=\"])[a-záéíóú]{5,}(?![\w>;=])", re.sub(r"<[^>]+>", " ", book.blocks[spot].html)))
    new = case.pick("palabra nueva", ("zafiro", "Tom &amp; Jerry", "ñandú"))
    before = book.blocks[spot].html
    book.blocks[spot].html = re.sub(rf"(?<!\w){old}(?!\w)", new, before, count=1)
    case.content(data, spot, old, new)
    after = unpack(write(case, book))
    changed = [n for n, d in files.items() if after.get(n) != d and not n.endswith((".opf", "nav.xhtml", ".ncx"))]
    case.check("solo cambia su archivo", len(changed) == 1, 1, changed, critical=True)
    if len(changed) == 1:
        a, b = files[changed[0]].decode(), after[changed[0]].decode()
        start = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), 0)
        end = next((i for i, (x, y) in enumerate(zip(a[::-1], b[::-1])) if x != y), 0)
        case.check("y solo esa palabra", len(a) - end - start <= len(old) + 2 and len(b) - end - start <= len(new) + 2, old, b[start:len(b) - end][:200], critical=True)


@family("epub", "rehecho", "difícil")
def rebuilt(case):
    """El mismo EPUB rehecho con el diseño de la aplicación conserva el texto, las notas y las láminas."""
    version = case.cycle("versión", (3, 2))
    what = tuple(RARE)[case.n % len(RARE)]
    case.apply("contenido", what)
    files, texts = source(case, version, extra=RARE[what])
    data = pack(files)
    case.content(data)
    book = read(case, data)
    out = write(case, book, rebuild_epub=True, epub2=case.pick("salida EPUB 2", (False, True)))
    text = content(unpack(out))
    gone = [t for t in texts if squash(t) not in text]
    case.check("no falta ningún párrafo", not gone, "", gone[:3], critical=True)
    if what not in ("nada raro", "audio", "oculto", "MathML", "SVG", "ruby", "comentarios"):
        rare = [w for w in re.findall(r"\w{3,}", re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>|&\S+?;", " ", RARE[what]))]
        lost = [w for w in rare if w not in text]
        case.check("no se pierde lo raro", not lost, rare, lost, critical=True)
    case.check("no falta ninguna nota", all(f"Notanúmero{c}" in text for c in (1, 2, 3)), 3, text.count("Notanúmero"), critical=True)
    valid(case, out)


@family("epub", "ciclos", "difícil", weight=0.5)
def cycles(case):
    """EPUB que se abre y se vuelve a guardar tres veces: el texto, los títulos y las láminas no se mueven."""
    book, rows = books.book(case.rng, chapters=3, paragraphs=5)
    out = write(case, book, "0.epub")
    seen = []
    for n in range(1, 4):
        again = read(case, out.read_bytes(), f"leido{n}.epub")
        seen.append(([(b.kind, visible(b.html)) for b in again.blocks], [visible(again.blocks[k].html) for k in again.candidates]))
        out = write(case, again, f"{n}.epub", **({"rebuild_epub": True} if case.n % 2 else {}))
    case.apply("rehecho", bool(case.n % 2))
    case.content(*[b.html for b in book.blocks])
    text = squash("".join(t for _, t in seen[0][0]))
    want = [squash(visible(NOTE.sub("", b.html))) for b in book.blocks if b.kind == "p"]
    case.check("no falta ningún párrafo", all(w in text for w in want), "", [w for w in want if w not in text][:3], critical=True)
    case.check("el segundo ciclo es igual que el primero", seen[1] == seen[0], len(seen[0][0]), _first_change(seen[0][0], seen[1][0]), critical=True)
    case.check("el tercero, igual que el segundo", seen[2] == seen[1], len(seen[1][0]), _first_change(seen[1][0], seen[2][0]), critical=True)
    valid(case, out)


def _first_change(a, b):
    return next((f"{x} → {y}" for x, y in zip(a, b) if x != y), f"{len(a)} → {len(b)} bloques")


@family("epub", "roto", "extrema")
def broken(case):
    """Zip cortado, sin paquete, referencias que faltan, XML mal cerrado, nombres raros, bucles y bombas: se abre lo que se puede o se
    explica con un BookError, nunca con un error crudo."""
    from lnc.motor import convert
    files, texts = source(case, case.pick("versión", (3, 2)))
    what = case.cycle("daño", ("cortado", "sin contenedor", "sin paquete", "capítulo que falta", "imagen que falta", "xml mal cerrado", "sin índice",
                               "paquete vacío", "mimetype raro", "enlace a la nada", "utf-16", "latin-1", "id repetido", "archivo repetido",
                               "bomba de entidades", "ruta hacia fuera", "vacío", "no es un zip", "espina repetida", "manifiesto sin tipo"))
    opf = files["OPS/libro.opf"]
    if what == "sin contenedor":
        del files["META-INF/container.xml"]
    elif what == "sin paquete":
        del files["OPS/libro.opf"]
    elif what == "capítulo que falta":
        del files["OPS/texto/cap2.xhtml"]
    elif what == "imagen que falta":
        del files["OPS/img/lámina 1.jpg"]
    elif what == "xml mal cerrado":
        files["OPS/texto/cap2.xhtml"] = files["OPS/texto/cap2.xhtml"].replace(b"</p>", b"", 2).replace(b"</body>", b"")
    elif what == "sin índice":
        files.pop("OPS/nav.xhtml", None), files.pop("OPS/toc.ncx", None)
    elif what == "paquete vacío":
        files["OPS/libro.opf"] = b""
    elif what == "enlace a la nada":
        files["OPS/texto/cap1.xhtml"] = files["OPS/texto/cap1.xhtml"].replace(b"</body>", b'<p><a href="nada.xhtml#x">Va a la nada</a></p></body>')
    elif what in ("utf-16", "latin-1"):
        text = files["OPS/texto/cap1.xhtml"].decode()
        text = re.sub(r"[—…“”]", "-", text).replace('encoding="utf-8"', f'encoding="{what if what == "utf-16" else "iso-8859-1"}"')
        files["OPS/texto/cap1.xhtml"] = text.encode(what)
    elif what == "id repetido":
        files["OPS/libro.opf"] = opf.replace(b'id="cap2"', b'id="cap1"')
    elif what == "bomba de entidades":
        lol = "".join(f'<!ENTITY a{n} "{f"&a{n - 1};" * 10}">' for n in range(1, 10))
        files["OPS/texto/cap1.xhtml"] = f'<?xml version="1.0"?><!DOCTYPE html [<!ENTITY a0 "ja">{lol}]><html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head><body><p>&a9;</p></body></html>'.encode()
    elif what == "ruta hacia fuera":
        files["OPS/libro.opf"] = opf.replace(b"texto/cap2.xhtml", b"../../../../fuera.xhtml")
    elif what == "espina repetida":
        files["OPS/libro.opf"] = opf.replace(b'<itemref idref="cap1"/>', b'<itemref idref="cap1"/><itemref idref="cap1"/>')
    elif what == "manifiesto sin tipo":
        files["OPS/libro.opf"] = opf.replace(b' media-type="application/xhtml+xml"', b"")
    data = pack(files)
    if what == "cortado":
        data = data[:len(data) * 2 // 3]
    elif what == "vacío":
        data = b""
    elif what == "no es un zip":
        data = b"%PDF-1.4 no lo soy" * 40
    elif what == "mimetype raro":
        data = data.replace(b"application/epub+zip", b"application/epub_zip")
    elif what == "archivo repetido":
        out = io.BytesIO(data)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(out, "a") as z:
                z.writestr("OPS/texto/cap1.xhtml", files["OPS/texto/cap1.xhtml"])
        data = out.getvalue()
    case.content(what, data)
    previous = case.dir / "salida.epub"
    previous.write_bytes(b"lo de antes")
    try:
        book = read(case, data)
    except convert.BookError as e:
        case.check("lo explica", len(str(e)) > 15, "un motivo", e)
        case.check("y no toca lo de antes", previous.read_bytes() == b"lo de antes", critical=True)
        case.check("se niega solo si no hay por dónde", what in ("cortado", "sin contenedor", "sin paquete", "paquete vacío", "vacío", "no es un zip", "manifiesto sin tipo",
                                                               "bomba de entidades"), what, e)
        return
    text = squash(" ".join(visible(b.html) for b in book.blocks))
    expected = [t for n, t in enumerate(texts) if not (what in ("capítulo que falta", "ruta hacia fuera", "id repetido") and 5 <= n < 10
                                                       or what in ("id repetido", "bomba de entidades", "utf-16", "latin-1") and n < 5)]
    gone = [t for t in expected if squash(t) not in text]
    case.check("lo legible entra entero", not gone, "", gone[:3], critical=True)
    if what in ("utf-16", "latin-1"):
        case.check("con sus acentos", "Capítulo1" in text, "Capítulo 1", text[:80], critical=True)
    write(case, book)


@family("epub", "word", "difícil")
def word(case):
    """Libro → Word → libro: párrafos, títulos, cursivas y notas siguen."""
    from lnc.motor import convert
    from lnc.motor.export import write_docx
    book, rows = books.book(case.rng, chapters=case.pick("capítulos", (1, 3)), paragraphs=6, pictures=case.pick("láminas", (0, 1)))
    case.content(*[b.html for b in book.blocks])
    out = case.dir / "libro.docx"
    case.engine(write_docx, book, rows, out)
    case.keep("libro.docx", out.read_bytes())
    again = case.engine(convert.analyze, out)
    want = [visible(NOTE.sub("", b.html)) for b in book.blocks if b.kind == "p"]
    text = squash(" ".join(visible(b.html) for b in again.blocks))
    gone = [t for t in want if squash(t) not in text]
    case.count("párrafos tras Word", len(want) - len(gone), len(want))
    case.check("no falta ningún párrafo", not gone, "", gone[:3], critical=True)
    case.check("no falta ninguna nota", text.count("deltraductor") >= len(rows), len(rows), text.count("deltraductor"), critical=True)
    titles = [squash(visible(again.blocks[k].html) or again.blocks[k].title) for k in again.candidates]
    case.check("los capítulos siguen", [squash(t) for _, t in rows] == titles, [t for _, t in rows], titles)
    pictures = sum(b.kind == "image" for b in book.blocks)
    case.check("las láminas siguen", sum(b.kind == "image" for b in again.blocks) >= pictures, pictures, sum(b.kind == "image" for b in again.blocks), critical=True)
    italics = lambda b: len(re.findall(r"<(?:i|em)\b", " ".join(x.html for x in b.blocks)))
    case.check("las cursivas siguen", italics(again) >= italics(book), italics(book), italics(again))
