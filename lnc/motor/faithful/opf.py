"""El OPF de la copia: manifiesto, orden de lectura y datos del libro, sin tocar lo que no cambió."""
import html
import re

from lnc.motor import convert

from .markup import OPENING_TAG, TOKEN, _attr, _rel, _set_attr, parse
from .reader import DC, OPF_NS, _book_meta

META_FIELDS = ("title", "author", "translator", "illustrator", "proofreader", "editor", "epub_by", "distributor",
               "publisher", "description", "subjects", "date", "book_type", "isbn", "asin", "source_url", "series",
               "volume", "franchise", "rating", "original_title", "romaji_title", "author_native", "illustrator_native")
# Elementos del OPF que salen de los datos del libro: si alguno cambió, se escriben de nuevo; el resto se copia
MANAGED_DC = ("title", "creator", "contributor", "publisher", "description", "subject", "date", "type", "identifier")


def _own_opf(own, name, patched):
    """El OPF editado a mano en el explorador del editor (own[name]), con lo que la app parchea ahora (patched: datos,
    portada, secciones quitadas) llevado encima; si eso ya no casa con lo editado, va lo editado tal cual."""
    mine = own.get(name)
    if mine is None:
        return patched
    base = own.get(name + "#base")
    if base is None or re.fullmatch(r"[0-9a-f]{16}", base):  # revisión de antes: solo su huella
        return mine
    merged = convert.merge_edits(base.split("\n"), mine.split("\n"), patched.split("\n"))
    return mine if merged is None else "\n".join(merged)


def _patch_opf(text, opf, opf_path, items, order, gone, file_order, new_items, cover, front, notes, book, lang):
    """content.opf con el spine en el orden de la lista y sin los archivos quitados, lo añadido en el manifiesto
    (cover: portada de la app, la primera; front: páginas de la app, tras la portada; notes: al final) y los datos
    del libro si cambiaron."""
    by_path = {path: ident for ident, (path, _, _) in items.items()}
    gone_ids = {by_path[p] for p in gone if p in by_path}
    # manifiesto
    # una pasada para todos: en la vista previa de una sección se quitan casi todos (era una por archivo)
    text = re.sub(r"\s*<(?:\w+:)?item\b[^>]*\bid=[\"']([^\"']+)[\"'][^>]*/>", lambda m: "" if m[1] in gone_ids else m[0], text)
    man_match = re.search(r"</((\w+:)?manifest)>", text)
    pfx = man_match.group(2) if man_match and man_match.group(2) else ""
    lines = "".join(f'\n    <{pfx}item id="{ident}" href="{_rel(opf_path, path)}" media-type="{media}"/>'
                    for ident, path, media in new_items)
    if man_match and lines:
        text = text.replace(man_match.group(0), lines + f"\n  {man_match.group(0)}", 1)
    elif lines:
        text = text.replace("</manifest>", lines + "\n  </manifest>", 1)
    # spine: los archivos con secciones en el orden de la lista; los demás en su sitio
    refs = {m.group(1): m.group(0) for m in re.finditer(r"<(?:\w+:)?itemref\b[^>]*\bidref=[\"']([^\"']+)[\"'][^>]*/>", text)}
    regenerated = {by_path[p] for p in [cover, *front, notes] if p in by_path}
    moving = [by_path[p] for p in file_order if p in by_path and p not in gone and by_path[p] not in regenerated]
    queue = iter(moving)
    moving_ids = set(moving)
    new_order = []
    for ident in order:
        if ident in gone_ids or ident in regenerated:
            continue
        new_order.append(next(queue) if ident in moving_ids else ident)
    by_new = by_path | {path: ident for ident, path, _ in new_items}
    ref = lambda path: f'<{pfx}itemref idref="{by_new[path]}"/>'
    body = [refs.get(i, f'<{pfx}itemref idref="{i}"/>') for i in new_order]
    body = ([ref(cover)] if cover else []) + body
    body = body[:1] + [ref(p) for p in front] + body[1:] + ([ref(notes)] if notes else [])
    if new_order != order or cover or front or notes:
        text = re.sub(r"(<(?:\w+:)?spine\b[^>]*>).*?(</(?:\w+:)?spine>)",
                      lambda m: m[1] + "\n    " + "\n    ".join(body) + "\n  " + m[2],
                      text, count=1, flags=re.S)
    # guía: sin referencias a archivos quitados
    gone_refs = {_rel(opf_path, path) for path in gone}
    text = re.sub(r"\s*<(?:\w+:)?reference\b[^>]*href=[\"']([^\"'#]*)(?:#[^\"']*)?[\"'][^>]*/>",
                  lambda m: "" if m[1] in gone_refs else m[0], text)
    # datos: si alguno cambió, los suyos se escriben de nuevo; lo demás (accesibilidad, Sigil…) se queda
    fresh = _book_meta(opf, book.origin)
    language = opf.find(f"{OPF_NS}metadata/{DC}language")
    old_lang = (language.text or "").strip() if language is not None else ""
    if all(getattr(book, f) == getattr(fresh, f) for f in META_FIELDS) and lang == old_lang:
        return text
    meta = parse(text, "metadata")
    if meta is None:
        return text
    unique = opf.get("unique-identifier", "")
    elements = list(zip(meta.children, opf.find(OPF_NS + "metadata")))

    def managed(element):
        if element.tag.startswith(DC):
            tag = element.tag.removeprefix(DC)
            return tag == "language" or (tag in MANAGED_DC
                                        and not (tag == "identifier" and element.get("id") == unique))
        return element.tag == OPF_NS + "meta" and (
            element.get("property") in ("belongs-to-collection", "dcterms:modified", "dcterms:alternative")
            or element.get("name", "").startswith("calibre:"))

    managed_ids = {e.get("id") for _, e in elements if e.get("id") and managed(e)}
    inner = text[meta.inner:meta.inner_end]
    for node, element in reversed(elements):
        if (managed(element) or element.get("id") in managed_ids
                or element.get("refines", "").removeprefix("#") in managed_ids):
            start = node.start - meta.inner
            while start and inner[start - 1].isspace():
                start -= 1
            inner = inner[:start] + inner[node.end - meta.inner:]

    epub2 = opf.get("version", "").startswith("2")
    ours = [f'<dc:title id="title">{html.escape(book.title)}</dc:title>',
            f"<dc:language>{html.escape(lang)}</dc:language>", *convert._metadata(book, epub2)]
    if not epub2:
        ours.append(f'<meta property="dcterms:modified">{convert.datetime.now(convert.timezone.utc):%Y-%m-%dT%H:%M:%SZ}</meta>')
    opening = text[meta.start:meta.inner]
    prefix = OPENING_TAG.match(opening)[1].removesuffix("metadata")
    package_attrs = next((m[3] for m in TOKEN.finditer(text, 0, meta.start)
                          if m[2] and m[2].rsplit(":", 1)[-1] == "package"), "")
    namespaces = [("dc", DC[1:-1])]
    if epub2:
        namespaces.append(("opf", OPF_NS[1:-1]))
    for ns_prefix, uri in namespaces:
        attr = f"xmlns:{ns_prefix}"
        if (_attr(meta.attrs, attr) or _attr(package_attrs, attr)) != uri:
            ours = [TOKEN.sub(lambda m: _set_attr(m[0], attr, uri)
                              if m[2] and not m[1] and (m[2].startswith(ns_prefix + ":") or f" {ns_prefix}:" in m[3])
                              else m[0], line, count=1) for line in ours]
    if prefix:
        ours = [re.sub(r"(<\/?)meta\b", rf"\1{prefix}meta", line) for line in ours]
    new_inner = inner.rstrip() + "\n    " + "\n    ".join(ours) + "\n  "
    return text[:meta.inner] + new_inner + text[meta.inner_end:]
