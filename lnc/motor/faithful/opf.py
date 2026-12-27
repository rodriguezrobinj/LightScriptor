"""El OPF de la copia: manifiesto, orden de lectura y datos del libro, sin tocar lo que no cambió."""
import html
import re

from lnc.motor import convert

from .markup import OPENING_TAG, TOKEN, _attr, _rel, _set_attr, parse
from .reader import DC, OPF_NS, _book_meta

# Dato del OPF -> campos del libro que salen de él: solo se escribe de nuevo el dato que cambió; el resto se copia
FIELDS = {"title": ("title", "original_title", "romaji_title"),
          "people": ("author", "translator", "illustrator", "proofreader", "editor", "epub_by", "distributor",
                     "author_native", "illustrator_native"),
          "publisher": ("publisher",), "description": ("description",), "subject": ("subjects",), "date": ("date",),
          "type": ("book_type",), "identifier": ("isbn", "asin", "source_url"),
          "series": ("series", "volume", "franchise"), "rating": ("rating",)}
FIRST_ONLY = ("title", "description", "date", "type")  # del segundo en adelante (subtítulo, otra fecha) no se leen
ROLES = ("aut", "trl", "ill", "pfr", "edt", "mrk", "dst")  # los que el libro guarda; el narrador o el fotógrafo se quedan
OURS = re.compile(r'<(?:dc:(\w+)|meta (?:refines="#([a-z]+)\d*"|property="([^"]+)"|name="([^"]+)"))')


def _field(name):
    """Dato de FIELDS al que pertenece un elemento del OPF por su nombre, propiedad o el id que le da _metadata."""
    return {"creator": "people", "contributor": "people", "dcterms:alternative": "title", "calibre:title_sort": "title",
            "belongs-to-collection": "series", "calibre:series": "series", "calibre:series_index": "series",
            "calibre:rating": "rating", "serie": "series", "coleccion": "series", "aut": "people", "trl": "people",
            "ill": "people", "pfr": "people", "edt": "people", "mrk": "people", "dst": "people"}.get(name, name)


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


def _patch_opf(text, opf, opf_path, items, order, gone, file_order, new_items, cover, front, notes, book, lang,
               extra_spine=(), item_props=None):
    """content.opf con el spine en el orden de la lista y sin los archivos quitados, lo añadido en el manifiesto
    (cover: portada de la app, la primera; front: páginas de la app, tras la portada; notes: al final) y los datos
    del libro si cambiaron."""
    item_props = item_props or {}
    by_path = {path: ident for ident, (path, _, _) in items.items()}
    gone_ids = {by_path[p] for p in gone if p in by_path}
    # manifiesto
    # una pasada para todos: en la vista previa de una sección se quitan casi todos (era una por archivo)
    text = re.sub(r"\s*<(?:\w+:)?item\b[^>]*\bid=[\"']([^\"']+)[\"'][^>]*/>", lambda m: "" if m[1] in gone_ids else m[0], text)
    man_match = re.search(r"</((\w+:)?manifest)>", text)
    pfx = man_match.group(2) if man_match and man_match.group(2) else ""
    lines = "".join(f'\n    <{pfx}item id="{ident}" href="{_rel(opf_path, path)}" media-type="{media}"'
                    f'{item_props.get(path, "")}/>'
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
    id_to_path = {ident: path for ident, (path, _, _) in items.items()}
    body_pairs = [(id_to_path.get(i, ""), refs.get(i, f'<{pfx}itemref idref="{i}"/>')) for i in new_order]
    body_pairs = ([(cover, ref(cover))] if cover else []) + body_pairs
    body_pairs = body_pairs[:1] + [(p, ref(p)) for p in front] + body_pairs[1:] + ([(notes, ref(notes))] if notes else [])
    has_spined = any(convert.valid_spine_placement(pl) != "none" for _, pl in extra_spine)
    if extra_spine:
        body_pairs = convert.place_extra_in_spine(body_pairs, [(p, ref(p), pl) for p, pl in extra_spine])
    body = [r for _, r in body_pairs]
    if new_order != order or cover or front or notes or has_spined:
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
    changed = {name for name, fields in FIELDS.items() if any(getattr(book, f) != getattr(fresh, f) for f in fields)}
    if lang != old_lang:
        changed.add("language")
    if not changed:
        return text
    meta = parse(text, "metadata")
    if meta is None:
        return text
    unique = opf.get("unique-identifier", "")
    source = opf.find(OPF_NS + "metadata")
    elements = list(zip(meta.children, source))
    first = {tag: source.find(DC + tag) for tag in (*FIRST_ONLY, "language")}
    refined = {m.get("refines", "").removeprefix("#"): (m.text or "").strip() for m in source.iter(OPF_NS + "meta")
               if m.get("property") == "role"}

    def managed(element):
        if element.tag.startswith(DC):
            tag = element.tag.removeprefix(DC)
            if _field(tag) not in changed or first.get(tag, element) is not element:
                return False
            if _field(tag) == "people":
                role = refined.get(element.get("id")) or element.get(OPF_NS + "role") or element.get("role")
                return role in ROLES if role else tag == "creator"
            value = (element.text or "").strip().lower()
            return tag != "identifier" or element.get("id") != unique and (  # el de Calibre y otros no se leen: se quedan
                value.startswith(("urn:isbn:", "urn:amazon:", "http://", "https://"))
                or element.get(OPF_NS + "scheme", "").upper() == "ISBN")
        name = element.get("property") or element.get("name", "")
        return element.tag == OPF_NS + "meta" and (name == "dcterms:modified" or _field(name) in changed)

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
    ours = [line for line in ours if _field(next(filter(None, OURS.match(line).groups()))) in changed]
    taken = set(re.findall(r"\bid\s*=\s*[\"']([^\"']+)", text[:meta.inner] + inner + text[meta.inner_end:]))
    for ident in re.findall(r'<dc:\w+ id="([^"]+)"|property="belongs-to-collection" id="([^"]+)"', "\n".join(ours)):
        ident = free = "".join(ident)
        while free in taken:  # ya es de otro elemento
            free = "lnc-" + free
        taken.add(free)
        if free != ident:
            ours = [re.sub(rf'(id="|refines="#){ident}"', rf'\1{free}"', line) for line in ours]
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
    # Al principio: de varios títulos, sinopsis o fechas, el del libro es el primero; detrás, el subtítulo ocupaba su sitio
    new_inner = "\n    " + "\n    ".join(ours) + inner.rstrip() + "\n  "
    return text[:meta.inner] + new_inner + text[meta.inner_end:]
