"""Integridad de punta a punta: un inventario propio (capítulos, párrafos, láminas, tablas, notas, enlaces y datos, cada uno con un
identificador que no depende de su sitio) comparado en cada paso, y la prueba de que el inventario ve los daños que se siembran."""
import hashlib
import html
import posixpath
import re
from collections import Counter
from urllib.parse import unquote, urldefrag

from benchmarks.core import family
from benchmarks.evaluation.epub import NOTE, pack, unpack
from benchmarks.evaluation.metrics import visible
from benchmarks.generators import books
from benchmarks.generators.paper import Paper, picture, random_look
from benchmarks.generators.text import Item, Prose

BLOCK = re.compile(r"<(p|h[1-6]|li|td|th|figcaption)\b[^>]*>(.*?)</\1>", re.S)
TAGS = ("i", "em", "b", "strong", "ruby", "sup")


def _id(*parts):
    return hashlib.sha256("\0".join(map(str, parts)).encode()).hexdigest()[:12]


def inventory(files):
    """{clase: [(identificador, lo que se lee)]} de los archivos de un EPUB, en el orden de la lectura."""
    opf_path = next(n for n in files if n.endswith(".opf"))
    opf, base = files[opf_path].decode("utf-8", "replace"), posixpath.dirname(opf_path)
    items = {re.search(r'\bid="([^"]+)"', m)[1]: posixpath.normpath(posixpath.join(base, unquote(html.unescape(re.search(r'\bhref="([^"]+)"', m)[1]))))
             for m in re.findall(r"<item\b[^>]*>", opf)}
    order = [items[i] for i in re.findall(r'<itemref\b[^>]*idref="([^"]+)"', opf) if i in items]
    out = {k: [] for k in ("capítulos", "párrafos", "láminas", "tablas", "notas", "enlaces", "formato", "datos")}
    for name in dict.fromkeys(order):
        if "contents" in name or "cover" in name or name not in files:
            continue
        body = re.sub(r"(?s)^.*?<body\b[^>]*>|</body>.*$", "", files[name].decode("utf-8", "replace"))
        for tag, inner in BLOCK.findall(body):
            text = visible(re.sub(r'<a\b[^>]*epub:type="noteref"[^>]*>.*?</a>', "", inner, flags=re.S))
            if not text:
                continue
            kind = "capítulos" if tag[0] == "h" else "párrafos"
            out[kind].append((_id(tag if tag[0] == "h" else "p", text), text))
            marks = Counter(t for t in re.findall(r"<(\w+)", inner) if t in TAGS)
            if marks:
                out["formato"].append((_id(text, sorted(marks.items())), f"{dict(marks)} {text[:60]}"))
        for table in re.findall(r"(?s)<table\b.*?</table>", body):
            out["tablas"].append((_id(re.sub(r"\s+", " ", re.sub(r"<(\w+)\b[^>]*>", r"<\1>", table))), visible(table)[:60]))
        for src in re.findall(r'<(?:img|image)\b[^>]*?(?:src|href)="([^"]+)"', body):
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(html.unescape(src))))
            out["láminas"].append((hashlib.sha256(files.get(target, b"")).hexdigest()[:12], target))
        for href, inner in re.findall(r'(?s)<a\b[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', body):
            path, anchor = urldefrag(html.unescape(href))
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(path))) if path and "://" not in path else name if not path else path
            page = files.get(target, b"").decode("utf-8", "replace")
            spot = re.search(rf'id="{re.escape(anchor)}"[^>]*>(.{{0,200}})', page, re.S) if anchor else None
            what = visible(spot[1])[:40] if spot else target if target in files or "://" in target else "ROTO"
            if anchor and not spot and "://" not in href:
                what = "ROTO"
            out["notas" if "noteref" in inner or re.fullmatch(r"\W*\d+\W*", visible(inner)) else "enlaces"].append((_id(visible(inner), what), f"{visible(inner)} → {what}"))
    for tag in ("title", "creator", "language", "identifier"):
        out["datos"] += [(_id(tag, visible(v)), f"{tag}: {visible(v)}") for v in re.findall(rf"(?s)<dc:{tag}\b[^>]*>(.*?)</dc:{tag}>", opf)]
    return out


def differences(before, after):
    """[(clase, qué, elemento)]: perdido, añadido o movido. Un elemento insertado no hace saltar a los que van detrás."""
    found = []
    for kind in before:
        a, b = Counter(k for k, _ in before[kind]), Counter(k for k, _ in after[kind])
        names = dict(before[kind]) | dict(after[kind])
        found += [(kind, "perdido", names[k]) for k in (a - b).elements()] + [(kind, "añadido", names[k]) for k in (b - a).elements()]
        common = set(a) & set(b)
        first, second = [k for k, _ in before[kind] if k in common], [k for k, _ in after[kind] if k in common]
        if a == b and first != second:
            found.append((kind, "movido", names[next(x for x, y in zip(first, second) if x != y)]))
    return found


def _epub(case, pictures=1):
    from lnc.motor import convert
    book, rows = books.book(case.rng, chapters=3, paragraphs=5, pictures=pictures)
    spot = rows[1][0] + 2
    book.blocks[spot:spot] = [convert.Block("p", 2, "<table><tr><td>Nivel</td><td>12</td></tr><tr><td>Fuerza</td><td>34</td></tr></table>")]
    rows = [(k + (k >= spot), t) for k, t in rows]
    book.candidates = [k for k, _ in rows]
    out = case.dir / "bueno.epub"
    case.engine(convert.write_epub, book, rows, out, endnotes=True)
    return unpack(out)


def _edit(files, pattern, new, count=1, skip=0):
    """Cambia la aparición número skip en los capítulos; None si no hay."""
    for name in sorted(n for n in files if re.search(r"sec\d+", n)):
        text = files[name].decode()
        found = list(re.finditer(pattern, text, re.S))
        if len(found) > skip:
            m = found[skip]
            return {**files, name: (text[:m.start()] + m.expand(new) + text[m.end():]).encode()}
    return None


SEEDS = {
    "párrafo perdido": lambda f: _edit(f, r"<p>(?:(?!<).){20,}</p>", ""),
    "párrafo repetido": lambda f: _edit(f, r"(<p>(?:(?!<).){20,}</p>)", r"\1\1"),
    "párrafos cambiados de sitio": lambda f: _edit(f, r"(<p>(?:(?!</p>).){20,}</p>)(\s*)(<p>(?:(?!</p>).){20,}</p>)", r"\3\2\1"),
    "una palabra cambiada": lambda f: _edit(f, r"(<p>(?:(?!<).){10,30}) \w+", r"\1 zafiro"),
    "un acento perdido": lambda f: _edit(f, r"(<p>(?:(?!<).)*?)ó", r"\1o"),
    "llamada de nota perdida": lambda f: _edit(f, r'<a\b[^>]*noteref[^>]*>.*?</a>', ""),
    "nota que va a otra": lambda f: _edit(f, r'(noteref[^>]*href="[^"#]*#\w*?)1"', r'\g<1>2"') or _edit(f, r'(href="[^"#]*#\w*?)1("[^>]*noteref)', r"\g<1>2\2"),
    "cursiva perdida": lambda f: _edit(f, r"<i>(.*?)</i>", r"\1"),
    "título bajado a párrafo": lambda f: _edit(f, r"<h1\b[^>]*>(.*?)</h1>", r"<p>\1</p>"),
    "celda perdida": lambda f: _edit(f, r"<td[^>]*>34</td>", ""),
    "lámina perdida": lambda f: _edit(f, r"<img\b[^>]*/>", ""),
    "lámina cambiada por otra": lambda f: {**f, **dict(zip(k := sorted(n for n in f if n.endswith(".jpg") and "/img/" in n)[:2], [f[n] for n in reversed(k)]))},
    "capítulo fuera de la lectura": lambda f: {n: re.sub(rb'<itemref idref="s1"[^>]*/>', b"", d) if n.endswith(".opf") else d for n, d in f.items()},
    "autora cambiada": lambda f: {n: d.replace(b"Autora Inventada", b"Otra Persona") if n.endswith(".opf") else d for n, d in f.items()},
    "página insertada": lambda f: _edit(f, r"(<h1\b[^>]*>.*?</h1>)", r"\1<p>Un aviso que nadie escribió.</p>"),
}


@family("recovery", "auditoria-sana", "control", variants=10 ** 5)
def audit_sound(case):
    """El mismo libro escrito dos veces no tiene diferencias, y cambiar solo el diseño no toca el contenido."""
    from lnc.motor import convert
    files = _epub(case)
    case.content(*[data for name, data in files.items() if not name.endswith((".opf", ".ncx"))])  # llevan fecha
    case.equal("igual a sí mismo", [], differences(inventory(files), inventory(dict(files))))
    book = convert.analyze(_saved(case, files))
    out = case.dir / "otro.epub"
    rows = [(k, book.blocks[k].title) for k in book.candidates]
    case.engine(convert.write_epub, book, rows, out, style=convert.ORIGINAL, contents=False, font=case.pick("letra", ("", *list(convert.FONTS)[1:4])))
    case.equal("solo cambia el diseño", [], differences(inventory(files), inventory(unpack(out))), critical=True)


def _saved(case, files):
    path = case.dir / "guardado.epub"
    path.write_bytes(pack(files))
    return path


@family("recovery", "auditoria-sembrada", "difícil")
def audit_seeded(case):
    """Un daño, o varios a la vez, en un EPUB bueno: el inventario ve cada uno, y uno solo no arrastra avisos falsos."""
    files = _epub(case)
    many = case.cycle("daños", (1, 1, 1, 2, 3))
    kinds = [tuple(SEEDS)[case.n % len(SEEDS)], *case.rng.sample(sorted(SEEDS), many - 1)]
    bad = files
    for kind in dict.fromkeys(kinds):
        changed = SEEDS[kind](bad)
        if changed is None or changed == bad:
            case.skip(f"no se pudo sembrar «{kind}»")
        bad = changed
        case.apply("daño", kind)
    case.content(*[data for name, data in bad.items() if not name.endswith((".opf", ".ncx"))])
    found = differences(inventory(files), inventory(bad))
    case.count("daños vistos", bool(found), 1)
    case.check("lo ve", found, kinds, "sin diferencias", critical=True)
    if many == 1:
        whole = kinds[0] in ("capítulo fuera de la lectura",)
        case.check("sin avisos en cascada", whole or len(found) <= 6, "≤ 6", f"{len(found)}: {found[:8]}")


@family("recovery", "cadena-completa", "difícil", weight=0.3)
def chain(case):
    """PDF → análisis → una palabra editada → revisión guardada → abrir otra vez → EPUB → abrir el EPUB: en cada paso está todo, y la
    edición es lo único que cambia."""
    from lnc.motor import convert
    from lnc.motor.series.files import identity
    from lnc.sesion import review
    prose, r = Prose(case.rng), case.rng
    paper, items = Paper(random_look(r, header="", footer="")), []
    for c in range(3):
        items += [Item("heading", f"Capítulo {c + 1}: {prose.title()}"), *(Item("p", t) for t in prose.story(6)), Item("image", data={"image": picture(r)})]
    paper.book(items)
    pdf = case.dir / "Obra.pdf"
    data = paper.save(pdf)
    case.keep("Obra.pdf", data)
    case.content(data)
    book = case.engine(convert.analyze, pdf)
    first = [(b.kind, b.html) for b in book.blocks]
    spot = r.choice([n for n, b in enumerate(book.blocks) if b.kind == "p" and len(visible(b.html).split()) > 8])
    old = visible(book.blocks[spot].html)
    words = old.split(" ")
    words[4] = "zafiro"
    new = " ".join(words)
    edit = [spot, spot + 1, html.escape(new, quote=False)]
    # Como la ventana: la edición queda en la revisión y se repite al abrir
    pristine = list(book.blocks)
    convert.edit_section(book, *edit)
    state = review.build_state({}, {"edits": [edit]}, book, len(pristine), pristine, {})
    review.sidefiles.write_json(review._review_path(pdf), state | {"pdf": review._fingerprint(pdf), "source_id": identity(pdf)})
    again = case.engine(convert.analyze, pdf)
    case.equal("analizar dos veces da lo mismo", first, [(b.kind, b.html) for b in again.blocks], critical=True)
    found = review.restore(pdf, again)
    if case.check("la revisión se reconoce", found.state, critical=True):
        review.replay_saved(pdf, again, found.state, found.moved)
    texts = [visible(b.html) for b in again.blocks if b.kind == "p"]
    case.check("la edición está", new in texts and old not in texts, new, texts[max(0, spot - 3):spot + 2], critical=True)
    out = case.dir / "Obra.epub"
    case.engine(convert.write_epub, again, [(k, visible(again.blocks[k].html)) for k in again.candidates], out)
    text = [visible(b.html) for b in case.engine(convert.analyze, out).blocks if b.kind == "p"]
    want = [new if t == old else t for t in (visible(h) for k, h in first if k == "p")]
    lost = Counter(want) - Counter(text)
    case.count("párrafos al final de la cadena", len(want) - lost.total(), len(want))
    case.check("no falta ningún párrafo", not lost, "", list(lost)[:3], critical=True)
    case.check("están los tres capítulos y las tres láminas", len(again.candidates) == 3 and sum(k == "image" for k, _ in first) == 3, "3 y 3",
               f"{len(again.candidates)} y {sum(k == 'image' for k, _ in first)}", critical=True)
