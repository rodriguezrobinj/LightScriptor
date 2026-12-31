"""Qué falta para publicar un libro: las comprobaciones de antes de generar (before) y las del archivo escrito (after).
Cada una dice si es un error, un aviso, un dato o algo que no se pudo comprobar, y nunca calla lo que no hizo."""
import html
import json
import re
import zipfile
from collections import Counter
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

import pymupdf
from PIL import Image

from lnc.motor import convert, design, epubcheck
from lnc.motor.convert.markup import is_raw_table

LEVELS = ("Error", "Aviso", "Información", "No comprobado")
AREAS = ("Contenido", "Índice", "Enlaces", "Notas", "Traducción", "Fuentes y licencias", "Imágenes", "Peso", "Accesibilidad",
         "Conversión", "Validación")
FORMATS = {".epub": "EPUB", ".pdf": "PDF", ".docx": "Word", ".html": "Web", ".md": "Markdown", ".txt": "Texto"}
STRICT = {"Borrador": {"Grave": "Aviso", "Revisar": "Información", "Menor": "Información"},
          "Normal": {"Grave": "Error", "Revisar": "Aviso", "Menor": "Información"},
          "Exigente": {"Grave": "Error", "Revisar": "Error", "Menor": "Aviso"}}
BASE = {"format": ".epub", "reader": "", "strict": "Normal", "max_mb": 0, "min_side": 600, "content": True,
        "epubcheck": True, "off": [], "ignored": []}
BUILTIN = {"EPUB para cualquier lector": BASE,
           "Kindle por correo": BASE | {"reader": "Kindle", "max_mb": 50},
           "Kobo": BASE | {"reader": "Kobo"},
           "Tienda o biblioteca": BASE | {"strict": "Exigente", "min_side": 1000},
           "PDF para imprimir": BASE | {"format": ".pdf", "min_side": 1200},
           "Word para corregir": BASE | {"format": ".docx", "strict": "Borrador", "min_side": 0}}
KIND_AREAS = {"broken-link": "Enlaces", "link": "Enlaces", "orphan-note": "Notas", "english": "Traducción",
              "english-left": "Traducción", "cjk-punct": "Traducción", "cjk-mark": "Traducción", "glossary": "Traducción",
              "name-variant": "Traducción", "gap": "Índice"}
# Lo que cada formato no puede llevar: (qué se busca en el libro, qué pasa con ello)
LOSSES = {".txt": (("marks", "cursivas y negritas", "se pierden"), ("images", "ilustraciones", "no van en el archivo"),
                   ("tables", "tablas", "quedan como texto seguido"), ("colors", "textos con color o tamaño propio", "pierden su aspecto")),
          ".md": (("colors", "textos con color o tamaño propio", "pierden su aspecto"),),
          ".docx": (("css", "hojas de estilo cambiadas a mano", "no se aplican en Word"),
                    ("extras", "archivos añadidos a mano", "no van en el Word")),
          ".html": (("extras", "archivos añadidos a mano", "no van en la página"),),
          ".pdf": (("extras", "archivos añadidos a mano", "no van en el PDF"), ("css", "hojas de estilo cambiadas a mano", "no se aplican en el PDF"))}


@dataclass
class Check:
    """id y subject identifican la comprobación para ignorarla. action: con qué se arregla desde la ventana."""
    id: str
    area: str
    level: str
    title: str
    detail: str = ""
    subject: str = ""
    page: int = 0
    action: str = ""
    issue: object = None   # el aviso de calidad del que sale, con su arreglo

    @property
    def key(self):
        return f"{self.id}|{self.subject}"


def clean_profile(value):
    """Un perfil guardado, con lo que falte puesto y lo imposible fuera (ajustes.json se edita a mano)."""
    value = value if isinstance(value, dict) else {}
    out = dict(BASE)
    out["format"] = value.get("format") if value.get("format") in FORMATS else BASE["format"]
    out["strict"] = value.get("strict") if value.get("strict") in STRICT else BASE["strict"]
    out["reader"] = value.get("reader") if value.get("reader") in convert.OUTPUT_PROFILES else ""
    for name, top in (("max_mb", 2000), ("min_side", 10_000)):
        n = value.get(name)
        out[name] = n if type(n) is int and 0 <= n <= top else BASE[name]
    for name in ("content", "epubcheck"):
        out[name] = value.get(name, True) is True
    out["off"] = [a for a in value.get("off") or () if a in AREAS]
    out["ignored"] = [k for k in value.get("ignored") or () if isinstance(k, str)]
    return out


def profiles(saved):
    """Los perfiles de fábrica y los del usuario, que pueden cambiar uno de fábrica con su mismo nombre."""
    own = {str(n): clean_profile(p) for n, p in saved.items()} if isinstance(saved, dict) else {}
    return {n: dict(p) for n, p in BUILTIN.items()} | own


def _count(book, kept):
    text = [b.html + b.opening for b in kept if b.kind in ("p", "heading")]
    return {"marks": sum(bool(re.search(r"<(?:i|b|em|strong)\b", t)) for t in text),
            "colors": sum(bool(re.search(r"style=\"[^\"]*(?:color|font-size)", t)) for t in text),
            "images": sum(b.kind == "image" for b in kept), "css": len(book.css_overrides), "extras": len(book.extra_files),
            "tables": sum(b.kind == "p" and (is_raw_table(b) or b.align.startswith("row")) for b in kept)}


def _side(data):
    try:
        with Image.open(BytesIO(data)) as im:
            return min(im.size)
    except (OSError, ValueError):
        return None


def left_out(pages):
    """(título, detalle) de las imágenes del original que no van al libro. pages: la página de cada una."""
    sheets = [str(p) for p in sorted(set(pages))]
    where = f"Página {sheets[0]}" if len(sheets) == 1 else f"Páginas {', '.join(sheets[:12])}{'…' if len(sheets) > 12 else ''}"
    return (f"{convert.counted(len(pages), 'imagen', 'imágenes')} del original no {'va' if len(pages) == 1 else 'van'} en el libro",
            f"{where}. No se han perdido: están en la lista como «Descartada». Con una elegida, la tecla I la pone en el libro.")


def before(book, chapters, removed, profile, *, issues=(), alts=None, options=None, pending=0, cover_lost=False, excluded=0,
           dropped=()):
    """[Check] del libro abierto para el formato y la exigencia de profile. issues: el informe de calidad sin lo ignorado.
    pending: párrafos de «Traducir» sin acabar. dropped: páginas de las imágenes descartadas."""
    out, ext, alts, options = [], profile["format"], alts or {}, options or {}
    level = STRICT[profile["strict"]]
    removed = set(removed)
    kept = [b for k, b in enumerate(book.blocks) if k not in removed and b.keep]

    def add(*args, **more):
        out.append(Check(*args, **more))
    for name, value, bad in (("title", book.title, "Error"), ("author", book.author, "Aviso")):
        if not value.strip():
            what = "título" if name == "title" else "autor"
            add(f"no-{name}", "Contenido", bad, f"Falta el {what}", "Los lectores ordenan la biblioteca con él.", action="metadata")
    if cover_lost:
        add("cover-lost", "Contenido", "Error", "No se encuentra la portada elegida", "El libro saldría con la suya.", action="metadata")
    if excluded:
        add("excluded", "Contenido", "Información", f"{convert.counted(excluded, 'fila')} fuera de la edición",
            "Son las que la lista marca como quitadas.")
    for i in issues:
        add("quality-" + i.kind, KIND_AREAS.get(i.kind, "Contenido"), level.get(i.level, "Información"), i.title, i.problem,
            str(i.text or i.page), i.page, "issue", i)
    if not chapters:
        add("no-chapters", "Índice", "Error", "Ningún capítulo elegido", "El libro saldría sin índice.")
    same = Counter(" ".join(t.split()).casefold() for _, t in chapters)
    for title, n in same.items():
        if not title:
            add("empty-title", "Índice", "Error", f"{convert.counted(n, 'capítulo')} sin título", "En el índice queda una línea vacía.",
                action="chapters")
        elif n > 1:
            add("same-title", "Índice", "Información", f"«{title}» se repite {n} veces en el índice", subject=title, action="chapters")
    if pending:
        add("pending", "Traducción", level["Revisar"], f"{convert.counted(pending, 'párrafo')} de «Traducir» sin terminar",
            "Están pendientes, con fallo o por revisar.", action="translate")
    pictures = [b for b in kept if b.kind == "image" and b.image]
    if dropped and ext != ".txt":
        title, detail = left_out(dropped)
        add("left-out", "Imágenes", "Aviso", title, detail, page=min(dropped), action="dropped")
    if ext != ".txt":
        blind = [b for b in pictures if not alts.get(convert.image_key(b.image))]
        if blind:
            add("no-alt", "Accesibilidad", level["Revisar"], f"{convert.counted(len(blind), 'ilustración', 'ilustraciones')} sin descripción",
                "Un lector de pantalla no puede decir qué se ve. Las decorativas pueden quedarse así.", page=blind[0].page, action="images")
        small = [(b, s) for b in pictures if (s := _side(b.image)) is not None and s < profile["min_side"]]
        if small:
            pages = ", ".join(str(b.page) for b, _ in small[:8])
            add("small-image", "Imágenes", level["Revisar"],
                f"{convert.counted(len(small), 'ilustración', 'ilustraciones')} por debajo de {profile['min_side']} px",
                f"La menor mide {min(s for _, s in small)} px de lado corto. Páginas {pages}.", page=small[0][0].page, action="images")
        unread = sum(_side(b.image) is None for b in pictures)
        if unread:
            add("unread-image", "Imágenes", "No comprobado", f"No se pudo medir {convert.counted(unread, 'ilustración', 'ilustraciones')}")
    weight = (len(book.cover) + sum(len(b.image) for b in kept if b.image)) / 1e6
    limit = profile["max_mb"]
    if limit and weight > limit and ext == ".epub" and not options.get("shrink") and not options.get("size_budget_mb"):
        add("heavy", "Peso", "Aviso", f"Las imágenes suman {weight:.0f} MB y el límite es {limit} MB",
            "Elige reducirlas o un peso máximo en Opciones.", action="options")
    denied = convert.restricted_font_options(options.get("font"), options.get("heading_font")) if ext == ".epub" else {}
    for family in sorted(set(denied.values())):
        add("font-denied", "Fuentes y licencias", "Error", f"«{family}» no permite incrustarse", "Saldrá otra letra en su lugar.",
            family, action="options")
    own = {Path(f).stem for name in ("font", "heading_font") if (f := options.get(name)) and name not in denied and Path(f).is_file()}
    for family in sorted(own) if ext in (".epub", ".pdf") else ():
        add("font-license", "Fuentes y licencias", "Aviso", f"«{family}» es una letra de este equipo",
            "El archivo permite incrustarla, pero solo su licencia dice si puedes repartirla.", family, action="options")
    have = _count(book, kept)
    for name, what, effect in LOSSES.get(ext, ()):
        if have[name]:
            add("loss-" + name, "Conversión", "Aviso", f"{have[name]} {what}: {effect}", f"Es un límite de {FORMATS[ext]}.")
    if book.origin and ext != ".epub":
        add("rebuilt", "Conversión", "Información", "El diseño del EPUB original se rehace", f"{FORMATS[ext]} no usa sus hojas de estilo.")
    return [c for c in out if c.area not in profile["off"]]


def _pdf_checks(path):
    out = []
    with pymupdf.open(path) as doc:
        if not len(doc):
            return [Check("pdf-empty", "Validación", "Error", "El PDF no tiene páginas")]
        loose = sorted({f[3] for page in doc for f in page.get_fonts() if f[1] == "n/a" and f[2] != "Type3"})
        for name in loose:
            out.append(Check("pdf-font", "Fuentes y licencias", "Aviso", f"«{name}» no va dentro del PDF",
                             "Otro equipo o la imprenta pondrán otra letra.", name))
        blank = [n + 1 for n, page in enumerate(doc) if not page.get_text().strip() and not page.get_images() and not page.get_drawings()]
        if blank:
            out.append(Check("pdf-blank", "Validación", "Información", f"{convert.counted(len(blank), 'página')} en blanco",
                             "Páginas " + ", ".join(map(str, blank[:12])) + ". Es normal si cada capítulo empieza a la derecha."))
        out.append(Check("pdf-open", "Validación", "Información", f"El PDF se abre y tiene {convert.counted(len(doc), 'página')}"))
    return out


def _docx_checks(path):
    out = []
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        for name in names:
            if name.endswith((".xml", ".rels")):
                try:
                    ET.fromstring(z.read(name))
                except ET.ParseError as e:
                    out.append(Check("docx-xml", "Validación", "Error", f"{name} está dañado", str(e), name))
        rels = "word/_rels/document.xml.rels"
        for rel in ET.fromstring(z.read(rels)) if rels in names else ():
            if rel.get("TargetMode") != "External" and "word/" + rel.get("Target", "") not in names:
                out.append(Check("docx-missing", "Validación", "Error", f"Falta {rel.get('Target')} dentro del Word", subject=rel.get("Target", "")))
    return out or [Check("docx-open", "Validación", "Información", "El Word está completo", "Todas sus partes se leen y ninguna falta.")]


def _text_checks(path):
    text, folder, out = Path(path).read_text(encoding="utf-8"), Path(path).parent, []
    if Path(path).suffix.lower() == ".md":
        for name in sorted(set(re.findall(r"!\[[^\]]*\]\(<?([^)>\s]+)>?\)", text))):
            from urllib.parse import unquote
            if not name.startswith(("http", "data:")) and not (folder / unquote(name)).is_file():
                out.append(Check("md-image", "Imágenes", "Error", f"Falta la imagen {name}", "Debe ir junto al Markdown.", name))
    return out or [Check("text-open", "Validación", "Información", "El archivo se lee como UTF-8")]


def _epub_checks(path, profile, checker):
    out = [Check("epub", "Validación", "Error", p, subject=p) for p in convert.check_epub(path)]
    out += [Check("access", "Accesibilidad", "Aviso", p, subject=p) for p in convert.check_accessibility(path)]
    for w in design.check_reader_compatibility(path, profile["reader"] or "Personalizado"):
        if w.severity != "Menor":
            out.append(Check("reader-" + w.rule, "Conversión", STRICT["Normal" if profile["strict"] == "Exigente" else "Borrador"][w.severity],
                             f"{w.reader} · {w.message}", w.suggestion, w.file, action="template"))
    for font in convert.embedded_system_fonts(path):
        out.append(Check("font-license", "Fuentes y licencias", "Aviso", f"El EPUB lleva «{font.family}», una letra de este equipo",
                         "Comprueba su licencia antes de repartirlo.", font.family, action="options"))
    if not profile["epubcheck"]:
        out.append(Check("epubcheck", "Validación", "No comprobado", "EPUBCheck está apagado en este perfil"))
    elif reason := checker.missing():
        out.append(Check("epubcheck", "Validación", "No comprobado", "Sin la validación oficial del W3C", reason, action="epubcheck"))
    else:
        try:
            found = checker.validate(path)
        except (RuntimeError, OSError) as e:
            out.append(Check("epubcheck", "Validación", "No comprobado", "EPUBCheck no pudo revisar el libro", str(e)))
        else:
            for name, where, message in found:
                rank = "Error" if name.startswith("Error") else "Aviso" if name == "Advertencia" else "Información"
                out.append(Check("epubcheck", "Validación", rank, message, where, message))
            if not any(name.startswith("Error") for name, _, _ in found):
                out.append(Check("epubcheck-ok", "Validación", "Información", "EPUBCheck da el libro por válido"))
    return out


def after(path, profile, source=None, checker=epubcheck, progress=None):
    """[Check] del archivo escrito. source: (book, chapters, removed, options) de los que salió, para ver si está todo su
    texto. Proceso de trabajo."""
    path, ext = Path(path), Path(path).suffix.lower()

    def step(n):
        if progress:
            progress(n, 3)
    step(0)
    try:
        out = (_epub_checks(path, profile, checker) if ext == ".epub" else _pdf_checks(path) if ext == ".pdf" else
               _docx_checks(path) if ext == ".docx" else _text_checks(path))
    except (OSError, ValueError, KeyError, RuntimeError, ET.ParseError, zipfile.BadZipFile) as e:
        return [Check("unreadable", "Validación", "Error", "El archivo no se puede leer", str(e))]
    step(1)
    size, limit = path.stat().st_size / 1e6, profile["max_mb"]
    out.append(Check("size", "Peso", "Error" if limit and size > limit else "Información",
                     f"Pesa {size:.1f} MB".replace(".", ","), f"El límite del perfil es {limit} MB." if limit else ""))
    if source and profile["content"]:
        out += _content(path, *source)
    elif source:
        out.append(Check("content", "Contenido", "No comprobado", "No se comparó el texto con el del libro", "Está apagado en este perfil."))
    step(3)
    return [c for c in out if c.area not in profile["off"]]


def _content(path, book, chapters, removed, options):
    """Lee el archivo escrito y busca en él todo el texto del libro."""
    from lnc.motor.compare import elements, report
    from lnc.motor.export import ir
    expected = elements.from_document(ir.build_document(
        book, chapters, removed, options.get("breaks", ()), options.get("replacements", ()), options.get("typography", False)))
    try:
        found = report.compare(expected, elements.read(path)[0], {}, {"format": path.suffix[1:].lower()})
    except convert.BookError as e:
        return [Check("content", "Contenido", "No comprobado", "No se pudo leer el texto del archivo", str(e))]
    lost = [d for d in found.lost if not d.text.startswith("Imagen de")]
    pictures = [d for d in found.lost if d.text.startswith("Imagen de")]
    out = [Check("content", "Contenido", "Error" if d.kind == "omitido" and len(d.text.split()) > 3 else "Aviso",
                 "Texto que no está en el archivo" if d.kind == "omitido" else "Texto cambiado al exportar",
                 f"{d.text} {d.detail}".strip(), d.text[:80], d.page) for d in lost[:50]]
    if len(lost) > 50:
        out.append(Check("content-more", "Contenido", "Error", f"Y {len(lost) - 50} fragmentos más"))
    if pictures and path.suffix.lower() != ".txt":
        out.append(Check("content-images", "Imágenes", "Aviso", f"{convert.counted(len(pictures), 'ilustración', 'ilustraciones')} "
                         "sin encontrar en el archivo", page=pictures[0].page))
    value = found.scores[0].value
    out.append(Check("content-score", "Contenido", "Información", "Texto del libro presente en el archivo · "
                     + ("sin medir" if value is None else f"{value:.2f} %".replace(".", ","))))
    return out


def split(checks, *ignored):
    """(las que cuentan, las ignoradas) según las claves guardadas en el libro, en el perfil o para siempre."""
    skip = set().union(*ignored)
    checks = sorted(checks, key=lambda c: (LEVELS.index(c.level), AREAS.index(c.area), c.page))
    return [c for c in checks if c.key not in skip], [c for c in checks if c.key in skip]


def verdict(checks):
    count = Counter(c.level for c in checks)
    said = " · ".join(convert.counted(count[n], one, many) for n, one, many in (
        ("Error", "error", "errores"), ("Aviso", "aviso", "avisos"), ("Información", "dato", "datos"),
        ("No comprobado", "comprobación sin hacer", "comprobaciones sin hacer")) if count[n])
    return ("Hay errores que corregir" if count["Error"] else "Se puede publicar con avisos" if count["Aviso"]
            else "Sin errores ni avisos") + (f" · {said}" if said else "")


def export(checks, ignored, path, title, name, profile):
    """El informe entero, con lo ignorado aparte, en .json o en una página .html."""
    rows = [{k: v for k, v in asdict(c).items() if k != "issue"} | {"ignored": c in ignored} for c in [*checks, *ignored]]
    if str(path).lower().endswith(".json"):
        text = json.dumps({"format": "lightscriptor-publication-1", "book": title, "profile": name,
                           "settings": {k: v for k, v in profile.items() if k != "ignored"}, "verdict": verdict(checks),
                           "checks": rows}, ensure_ascii=False, indent=1)
    else:
        cells = "".join("<tr>" + "".join(f"<td>{html.escape(str(v))}</td>" for v in (
            r["level"] + (" (ignorado)" if r["ignored"] else ""), r["area"], r["page"] or "", r["title"], r["detail"])) + "</tr>" for r in rows)
        text = (f'<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Publicación · {html.escape(title)}</title><style>'
                'body{font:15px/1.45 "Segoe UI",sans-serif;margin:24px;color:#222}table{border-collapse:collapse;width:100%}'
                'th,td{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}th{background:#f3f3f3}'
                f'</style></head><body><h1>{html.escape(title)}</h1><p>{html.escape(name)} · {FORMATS[profile["format"]]} · '
                f'exigencia {profile["strict"].lower()}</p><p><strong>{html.escape(verdict(checks))}</strong></p><table><tr>'
                + "".join(f"<th>{h}</th>" for h in ("Nivel", "Área", "Página", "Comprobación", "Detalle")) + f"</tr>{cells}</table></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
