"""«Muestra» de la ventana de CSS: una página pequeña con el elemento de la regla donde está el cursor, con todo el CSS
del libro, y a su lado el mismo sin ese atributo. Sin Qt: css_panel la enseña en su vista de Chromium."""

import html
import json
import posixpath
import re
from dataclasses import dataclass
from urllib.parse import quote, unquote
from xml.etree import ElementTree

from lnc.editor import editor

NAME = "lnc-muestra.xhtml"  # junto al .css: sus url(…) relativas siguen valiendo
_PAGES = "Actúa al pasar de página en el lector: en una muestra suelta no se ve."
_HYPHENS = "El lector parte las palabras con su diccionario: la muestra no las parte."
_CUT_AT = 260  # letras del libro que enseña la muestra, más o menos
_LONG = 120  # mejor un elemento de varias líneas: en «—Sí.» no se ven ni la sangría ni la alineación
_BLOCKS = ("p", "h1", "h2", "h3", "h4", "h5", "h6")
_INLINE = ("a", "b", "strong", "i", "em", "u", "s", "small", "span", "sub", "sup", "img", "br", "rt", "rp", "ruby", "code",
           "mark", "q", "cite")
_GROUPS = ("table", "ol", "ul", "dl")
_XHTML = "http://www.w3.org/1999/xhtml"
_PREFIX = {"http://www.idpf.org/2007/ops": "epub:", "http://www.w3.org/1999/xlink": "xlink:",
           "http://www.w3.org/XML/1998/namespace": "xml:"}
_PSEUDO_ELEMENT = re.compile(r"(?:::[\w-]+(?:\([^)]*\))?|:(?:before|after|first-letter|first-line))\s*$", re.I)
_TEXTS = ("El archivista cerró el libro y miró por la ventana. Llovía sobre los tejados de la ciudad, y nadie "
          "recordaba ya cuándo había empezado.",
          "—Mañana saldrá el sol —dijo en voz baja, como si alguien pudiera oírlo al otro lado de la calle.")
_AROUND = "Cerró el libro sin hacer ruido.", "—Mañana saldrá el sol —dijo."  # cortos: que quepan las dos mitades
_PICTURE = ("data:image/svg+xml," + quote('<svg xmlns="http://www.w3.org/2000/svg" width="240" height="150"><rect '
            'width="240" height="150" fill="#b8c4d6"/><path d="M0 150 80 60l50 50 40-35 70 75z" fill="#7388a8"/></svg>'))


@dataclass
class Sample:
    """Lo que enseña la muestra: page (bytes del XHTML) y los textos de encima."""
    title: str
    about: str
    note: str
    page: bytes
    probe: str  # JavaScript que contesta same (quitarlo no cambia nada), empty (sin espacio que sombrear) u ok


def rule_at(text, pos):
    """(regla, declaración o None) de la hoja text donde está el cursor; fuera de las reglas, la siguiente."""
    rules = [r for r in editor.css_rules(text) if not re.match(r"@(?!font-face|page)", r.head, re.I)]
    if not rules:
        return None, None

    def line_end(i):
        end = text.find("\n", i)
        return len(text) if end < 0 else end

    pos += len(text[pos:line_end(pos)]) - len(text[pos:line_end(pos)].lstrip())  # en la sangría: lo de su línea
    rule = next((r for r in reversed(rules) if r.start <= pos <= line_end(r.close)), None)
    if rule is None:
        return next((r for r in rules if r.start > pos), rules[-1]), None
    return rule, next((d for d in reversed(rule.decls) if d[2] <= pos <= line_end(d[3]) and pos < rule.close), None)


def selectors(head):
    """Los selectores de una regla: «h1, p:is(.a, .b)» → [«h1», «p:is(.a, .b)»]."""
    return [s.strip() for s in re.findall(r"(?:\((?:[^()]|\([^()]*\))*\)|[^,(])+", head) if s.strip()]


def _compounds(selector):
    """[(combinador con el anterior, etiqueta, clases, id)] del selector, sin <html>, <body> ni pseudoclases."""
    plain = re.sub(r"\[[^\]]*\]|::?[\w-]+(?:\((?:[^()]|\([^()]*\))*\))?", "", selector)
    out = []
    for mark, name in re.findall(r"\s*([>+~])?\s*([^\s>+~]+)", plain):
        tag = re.match(r"[\w-]+", name)
        out.append((mark, tag[0].lower() if tag else "", re.findall(r"\.([\w-]+)", name),
                    next(iter(re.findall(r"#([\w-]+)", name)), "")))
    while out and out[0][1] in ("html", "body"):
        out.pop(0)
    return out


def _local(node):
    return node.tag.rsplit("}", 1)[-1]


def _chain(node, compounds, parents):
    """Los elementos del libro que casan con el selector, el último node; None si no casa."""
    *rest, (mark, tag, classes, ident) = compounds
    if (tag and _local(node).lower() != tag or ident and node.get("id") != ident
            or not set(classes) <= set((node.get("class") or "").split())):
        return None
    if not rest:
        return [node]
    around = []
    parent = parents.get(node)
    if mark in ("+", "~"):
        before = list(parent)[:list(parent).index(node)] if parent is not None else []
        around = before[-1:] if mark == "+" else before[::-1]
    else:
        while parent is not None:
            around.append(parent)
            parent = parents.get(parent) if not mark else None
    return next((found + [node] for other in around if (found := _chain(other, rest, parents))), None)


def _links(path, raw):
    """Las hojas de estilo que enlaza la página path, en orden: rutas dentro del EPUB."""
    out = []
    for tag in re.findall(r"<link\b[^>]*>", raw, re.I):
        href = re.search(r"""\bhref\s*=\s*["']([^"']+)""", tag, re.I)
        if href and re.search(r"\brel\s*=\s*[\"'][^\"']*stylesheet", tag, re.I):
            out.append(posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(html.unescape(href[1])))))
    return out


def _pages(files, css_path, current):
    """(ruta, texto, hojas) de cada página del libro que usa css_path, la del capítulo abierto primero."""
    names = [n for n in files if n.lower().endswith((".xhtml", ".html", ".htm")) and not n.endswith(NAME)]
    for name in sorted(names, key=lambda n: n != current):
        raw = files[name].decode("utf-8", "replace")
        sheets = _links(name, raw)
        if css_path in sheets:
            yield name, raw, sheets


def _find(pages, compounds):
    """(ruta, raíz, <body>, padres, elementos que casan) de un elemento del libro con ese selector, o None."""
    for path, raw, _ in pages:
        if not all((not tag or re.search(rf"<{re.escape(tag)}[\s/>]", raw, re.I)) and all(c in raw for c in classes)
                   for _, tag, classes, _ in compounds):
            continue  # sin leer la página entera: un libro tiene cientos
        # las entidades de HTML (&nbsp;) no existen en XML sin su DTD
        text = re.sub(r"&(?!(?:amp|lt|gt|quot|apos);)\w+;", lambda m: html.unescape(m[0]), raw)
        try:
            root = ElementTree.fromstring(text.encode("utf-8"))
        except (ElementTree.ParseError, ValueError, LookupError):
            continue
        body = next((e for e in root if _local(e) == "body"), None)
        if body is None:
            continue
        parents = {child: node for node in body.iter() for child in node}
        best = None
        for node in body.iter():
            if node is not body and (found := _chain(node, compounds, parents)) and body not in found:
                best = best or found
                if len("".join(node.itertext())) >= _LONG:
                    best = found
                    break
        if best:
            return path, root, body, parents, best
    return None


def _open(node, path):
    """La etiqueta de apertura de node, con las rutas de sus imágenes desde la raíz del EPUB."""
    out = [_local(node)]
    if out[0] == "svg":
        out.append('xmlns="http://www.w3.org/2000/svg"')
    for key, value in node.attrib.items():
        ns, _, name = key.rpartition("}")
        prefix = _PREFIX.get(ns[1:], None) if ns else ""
        if prefix is None:
            continue
        if name in ("src", "href") and _local(node) != "a" and not re.match(r"[\w.+-]+:|#", value):
            value = "/" + quote(posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(value))))
        out.append(f'{prefix}{name}="{html.escape(value)}"')
    return "<" + " ".join(out) + ">"


def _markup(node, path, need, left):
    """El XHTML de node, cortado cuando se acaban las letras left[0]; need [ya salió, elemento]: antes de él, entero."""
    if _local(node) in ("script", "style"):
        return ""

    def words(text):
        text = text or ""
        if left[0] <= 0 and need[0]:
            return ""
        whole = not need[0] or len(text) <= left[0] + 40
        cut = text if whole else text[:left[0]].rsplit(" ", 1)[0] + "…"
        left[0] -= len(text)
        return html.escape(cut, quote=False)

    out = [_open(node, path), words(node.text)]
    for child in node:
        if left[0] <= 0 and need[0]:
            break
        left[0] -= 12  # una celda o una imagen sin letras también ocupan
        out.append(_markup(child, path, need, left))
        out.append(words(child.tail))
    if node is need[1]:
        need[0] = True
    return "".join(out) + f"</{_local(node)}>"


def _from_book(found):
    """El trozo del libro alrededor de lo que casa: el bloque, tabla o lista del elemento entre sus vecinos."""
    path, _, body, parents, chain = found
    top = chain[-1]
    while (parent := parents[top]) is not body and (_local(top) in _INLINE or any(
            _local(a) in _GROUPS or a in chain for a in _above(parent, body, parents))):
        top = parent
    siblings = list(parents[top])
    at = siblings.index(top)
    before = next((s for s in siblings[:at] if s in chain), None)
    if before is None and at and _local(siblings[at - 1]) in _BLOCKS:
        before = siblings[at - 1]
    after = siblings[at + 1] if at + 1 < len(siblings) and _local(siblings[at + 1]) in _BLOCKS else None
    out = "".join(_markup(e, path, [e is not top or top is chain[-1], chain[-1]], [_CUT_AT if e is top else _CUT_AT // 3])
                  for e in (before, top, after) if e is not None)
    if before is None and after is None:
        out += f"<p>{_AROUND[1]}</p>"  # solo en su página: con algo debajo se ve el espacio que deja
    for parent in _above(parents[top], body, parents):
        out = _open(parent, path) + out + f"</{_local(parent)}>"
    return out


def _above(node, body, parents):
    """node y los que lo contienen, hasta el <body> sin él."""
    out = []
    while node is not body:
        out.append(node)
        node = parents[node]
    return out


def _example(compounds):
    """Lo mismo con un texto de ejemplo: el libro no tiene ningún elemento con ese selector."""
    def element(compound, inner=None):
        _, tag, classes, ident = compound
        tag = tag or ("div" if inner else {"lista": "ol", "nota": "div"}.get(next(iter(classes), ""), "p"))
        attrs = (f' class="{html.escape(" ".join(classes))}"' if classes else "") + (f' id="{html.escape(ident)}"' if ident else "")
        if tag in ("hr", "br"):
            return f"<{tag}{attrs}/>"
        if tag == "img":
            return f'<img{attrs} alt="" src="{_PICTURE}"/>'
        row = "<tr><td>Fuerza</td><td>12</td></tr>"
        fill = {"table": f"<tr><th>Atributo</th><th>Valor</th></tr>{row}<tr><td>Magia</td><td>30</td></tr>",
                "tr": "<td>Fuerza</td><td>12</td>", "td": "Fuerza", "th": "Atributo", "li": "Un elemento de la lista",
                "ol": "<li>El primero</li><li>El segundo</li>", "ul": "<li>El primero</li><li>El segundo</li>",
                "div": f"<p>{_TEXTS[0]}</p>", "blockquote": f"<p>{_TEXTS[1]}</p>", "section": f"<p>{_TEXTS[0]}</p>",
                "p": "* * *" if "brk" in classes else _TEXTS[0], "h1": "Capítulo 1", "a": "un enlace", "rt": "かな",
                "svg": ""}.get(tag, "Un subtítulo" if tag in _BLOCKS else "un texto")
        inner = inner or fill
        if tag == "table" and re.match(r"<t[dh]\b", inner):
            inner = f"<tr>{inner}</tr>"
        out = f"<{tag}{attrs}>{inner}</{tag}>"
        return out * 2 if tag in ("li", "td", "th") else out

    marks = [c[0] for c in compounds[1:]] + [None]
    out, first = "", compounds[-1]
    for compound, mark in zip(reversed(compounds), reversed(marks)):
        if mark in ("+", "~"):
            out = element(compound) + out
        else:
            out, first = element(compound, out or None), compound
    tag = first[1]
    if tag in ("td", "th", "tr", "tbody", "thead"):
        out = f"<table>{out if tag not in ('td', 'th') else f'<tr>{out}</tr>'}</table>"
    elif tag == "li":
        out = f"<ul>{out}</ul>"
    elif tag == "rt":
        out = f"<p><ruby>漢字{out}</ruby></p>"
    elif tag in _INLINE:
        out = f"<p>El archivista cerró {out} y miró por la ventana.</p>"
    return f"<p>{_AROUND[0]}</p>{out}<p>{_AROUND[1]}</p>"


def _half(selector, name):
    """El selector solo dentro de la mitad name de la muestra, sin cambiar lo que pesa (:where)."""
    tail = _PSEUDO_ELEMENT.search(selector)
    main, tail = (selector[:tail.start()], tail[0]) if tail else (selector, "")
    main = re.sub(r"(^|[\s>+~])body(?=[.#:\[]|$)([^\s>+~]*)$", r"\1lnc-body\2", main, flags=re.I)  # cada mitad hace de <body>
    return f"{main or '*'}:where(.{name}, .{name} *){tail}"


def _describe(prop):
    if prop in editor.CSS_PROPS:
        return editor.CSS_PROPS[prop]
    family = next((p for p in (prop.rsplit("-", 1)[0], prop.split("-", 1)[0]) if p in editor.CSS_PROPS), "")
    return editor.CSS_PROPS.get(family, "")


def build(files, css_path, text, rule, decl, current=None):
    """La muestra de la regla rule y su declaración decl (None: la regla entera) de la hoja text de css_path. files:
    {ruta: bytes} del EPUB; current: la página del capítulo abierto."""
    prop, value = (decl[0], decl[1]) if decl else ("", "")
    names = selectors(rule.head)
    pages = list(_pages(files, css_path, current))
    font = rule.head.lower().startswith("@font-face")
    found, selector = None, names[0] if names else rule.head
    if not rule.head.startswith("@"):
        for name in names:  # el primero que el libro tenga
            if found := _find(pages, _compounds(name) or [("", "p", [], "")]):
                selector = name
                break
    last = re.sub(r"^.*[\s>+~]", "", selector)
    whole_page = bool(re.match(r"(html|:root)\b", last, re.I))
    kindle = any("amzn" in at.lower() for at in rule.at)
    spacing = prop.split("-")[0] in ("margin", "padding")
    note = ""
    if kindle:
        note = "Solo la usan los Kindle: aquí no se ve su efecto."
    elif rule.head.lower().startswith("@page") or re.match(r"(page-)?break-|orphans$|widows$", prop):
        note = _PAGES
    elif re.search(r"hyphen", prop):
        note = _HYPHENS
    elif font:
        note = "Se ve en los textos cuya regla use esta «font-family»."
    elif whole_page:
        note = "Vale para la página entera: la muestra lo lleva puesto."
    compare = not note and not spacing
    if len(names) > 1:
        others = [n for n in names if n != selector]
        more = f" y {len(others) - 4} más" if len(others) > 4 else ""
        note = f"{note} La regla vale también para {', '.join(others[:4])}{more}.".strip()

    if font:
        family = next((v for p, v, *_ in rule.decls if p == "font-family"), "serif")
        style = html.escape(f"font-family: {family}; text-indent: 0")
        content = "".join(f'<p style="{style}">{t}</p>' for t in (
            _TEXTS[0], "ABCDEFGHIJKLMNÑOPQRSTUVWXYZ", "abcdefghijklmnñopqrstuvwxyz", "áéíóúü ¿? ¡! «» — 0123456789"))
    elif found:
        content = _from_book(found)
    else:
        content = _example(([] if rule.head.startswith("@") else _compounds(selector)) or [("", "p", [], "")])

    css = text
    if not rule.head.startswith("@") and not whole_page:
        inside = text[rule.open:rule.close]
        css = text[:rule.start] + ", ".join(_half(n, "lnc-con") for n in names) + " {" + inside
        if compare and decl:
            css += "\n" + ", ".join(_half(n, "lnc-sin") for n in names) + " {" + text[rule.open:decl[2]] + text[
                decl[3]:rule.close]
        css += text[rule.close:]
    css = re.sub(r"(?<![\w.#-])body(\s*>)", r":is(body, lnc-body)\1", css)

    sheets = next((s for p, _, s in pages if not found or p == found[0]), [css_path])
    head = "".join(f"<style>{html.escape(css, quote=False)}</style>" if s == css_path else
                   f'<link rel="stylesheet" type="text/css" href="/{quote(s)}"/>' for s in dict.fromkeys(sheets))
    body_class = html.escape(found[2].get("class") or "") if found else ""
    page_class = html.escape(found[1].get("class") or "") if found else ""
    what = f"«{prop}»" if prop else "la regla"
    halves = [("lnc-con", f"Con {what}"), ("lnc-sin", f"Sin {what}")] if compare else [("lnc-con", "")]
    tag = ("all: initial; display: block; font: 600 12px 'Segoe UI', sans-serif; color: #5f6b7a; margin: {} 0 10px; "
           "padding-top: 8px; border-top: 1px solid #d5dae1")
    body = "".join((f'<lnc-tag style="{tag.format("26px" if i else "0")}">{label}</lnc-tag>' if label else "")
                   + f'<lnc-body class="{name} {body_class}" style="display: block">{content}</lnc-body>'
                   for i, (name, label) in enumerate(halves))
    page = ('<?xml version="1.0" encoding="utf-8"?>\n'
            f'<html xmlns="{_XHTML}" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'xmlns:xlink="http://www.w3.org/1999/xlink" class="{page_class}" lang="es"><head><title>Muestra</title>'
            f'{head}</head><body class="{body_class}">{body}</body></html>')
    title = "@font-face" if font else selector
    if prop:
        title += f"  ·  {prop}: {value}"
    pseudo = _PSEUDO_ELEMENT.search(selector)
    main = selector[:pseudo.start()] if pseudo else selector
    probe = _PROBE % json.dumps({
        "compare": compare, "space": prop if spacing and not kindle and not whole_page else "",
        "pseudo": pseudo[0].strip() if pseudo else "",
        "selector": re.sub(r"(^|[\s>+~])body(?=[.#:\[]|$)([^\s>+~]*)$", r"\1lnc-body\2", main, flags=re.I)})
    about = _describe(prop) if prop else "La regla entera: pon el cursor en un atributo para ver solo el suyo"
    return Sample(title, about, note, page.encode("utf-8"), probe)


# Tras cargar: ¿cambia algo quitar el atributo? (estilos calculados de las dos mitades); y margen y relleno,
# sombreados como en las herramientas de un navegador, con su medida
_PROBE = """
(function (o) {
  var con = document.querySelector('.lnc-con'), sin = document.querySelector('.lnc-sin');
  if (!con) return 'ok';
  function all(e) { return [e].concat(Array.prototype.slice.call(e.querySelectorAll('*'))); }
  function plain(style, name) {  // «start» y «left» se ven igual
    var v = style.getPropertyValue(name);
    return name === 'text-align' && style.direction === 'ltr' ? v.replace('start', 'left').replace('end', 'right') : v;
  }
  if (o.compare && sin) {
    var a = all(con), b = all(sin), kinds = [null].concat(o.pseudo ? [o.pseudo.replace(/^:+/, '::')] : []);
    for (var i = 0; i < a.length; i++) for (var k = 0; k < kinds.length; k++) {
      var x = getComputedStyle(a[i], kinds[k]), y = getComputedStyle(b[i], kinds[k]);
      for (var j = 0; j < x.length; j++) if (plain(x, x[j]) !== plain(y, x[j])) return 'ok';
    }
    return 'same';
  }
  if (!o.space) return 'ok';
  var kind = o.space.split('-')[0], sides = ['top', 'right', 'bottom', 'left'];
  if (sides.indexOf(o.space.split('-')[1]) >= 0) sides = [o.space.split('-')[1]];
  function box(x, y, w, h, css, text) {
    var e = document.createElement('div');
    e.className = 'lnc-espacio';
    e.style.cssText = 'all:initial;position:absolute;pointer-events:none;box-sizing:border-box;overflow:hidden;' +
      'display:flex;align-items:center;justify-content:center;font:10px "Segoe UI",sans-serif;color:#3b3b3b;' +
      'left:' + (x + scrollX) + 'px;top:' + (y + scrollY) + 'px;width:' + w + 'px;height:' + h + 'px;' + css;
    if (text) e.textContent = text;
    document.documentElement.appendChild(e);
  }
  function draw() {
    document.querySelectorAll('.lnc-espacio').forEach(function (e) { e.remove(); });
    var drawn = 0, found = [];
    try { found = all(con).filter(function (e) { return e.matches(o.selector); }).slice(0, 8); } catch (err) {}
    found.forEach(function (e) {
      var r = e.getBoundingClientRect(), s = getComputedStyle(e);
      if (!r.width && !r.height) return;
      function px(name) { return parseFloat(s.getPropertyValue(name)) || 0; }
      var bt = px('border-top-width'), br = px('border-right-width'), bb = px('border-bottom-width'),
          bl = px('border-left-width');
      box(r.left, r.top, r.width, r.height, 'border:1px dashed #7a8ca3;');
      sides.forEach(function (side) {
        var v = px(kind + '-' + side), row = side === 'top' || side === 'bottom', x, y, w, h;
        if (v < 0.5) return;
        drawn++;
        if (kind === 'margin') {
          x = side === 'left' ? r.left - v : side === 'right' ? r.right : r.left;
          y = side === 'top' ? r.top - v : side === 'bottom' ? r.bottom : r.top;
          w = row ? r.width : v; h = row ? v : r.height;
        } else {
          x = side === 'right' ? r.right - br - v : r.left + bl;
          y = side === 'bottom' ? r.bottom - bb - v : r.top + bt;
          w = row ? r.width - bl - br : v; h = row ? v : r.height - bt - bb;
        }
        box(x, y, w, h, 'background:' + (kind === 'margin' ? 'rgba(246,178,107,.55)' : 'rgba(147,196,125,.55)') + ';',
            (row ? v >= 11 : v >= 34) ? String(Math.round(v * 10) / 10).replace('.', ',') + ' px' : '');
      });
    });
    return drawn;
  }
  addEventListener('resize', draw);
  addEventListener('load', draw);
  if (document.fonts) document.fonts.ready.then(draw);  // la letra del libro llega tarde y mueve el texto
  return draw() ? 'ok' : 'empty';
})(%s)
"""
