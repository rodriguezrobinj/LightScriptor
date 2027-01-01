"""Prepara libros y ejecuta conversiones individuales, por lotes y en ómnibus."""

import contextlib
import hashlib
import html
import logging
import os
import pickle
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import replace
from lnc.motor import artwork, convert, design
from lnc.util import sidefiles
from pathlib import Path
from lnc.motor.convert.pdf_input import DAMAGED
from lnc.motor.convert.pdf_ocr import OCR_FAILED
from lnc.motor.convert.sections import WORD_DRAWING
from lnc.motor.ocr.corrections import TAIL
from lnc.motor.series.files import fingerprint, identity, volume_epub
from .paths import _epub_name, _font_file, _has_epub, _image_file, _network_path, _out, _sources
from .fields import (BOOK_FIELDS, EPUB_DEFAULTS, EPUB_STYLE_APP, EPUB_STYLE_ORIGINAL, FIELD_DEFAULTS, HEADING_OWN, LANG,
                     TOC_TITLES, epub_look, switch_epub_style)
from .profiles import _threshold
from .review import _fit_review, _read_review, _replay, _review_for, _review_path, inherited_for, unused_entries
from .rows import _block_title, _new_row_kinds, plan as _plan

LOG = logging.getLogger("app")  # el mismo nombre que la ventana: registro.log no cambia


def _toc_page(doc):
    """Página del índice impreso (desde 0) entre las 30 primeras de doc; None si no lo tiene."""
    for n in range(min(30, doc.page_count if doc else 0)):
        if any(line.strip().lower() in TOC_TITLES for line in doc[n].get_text().splitlines()):
            return n
    return None


ANALYSES_KEPT = 6  # análisis de PDF guardados en disco: los libros en que se trabaja (cada uno pesa como sus láminas)


class _BookUnpickler(pickle.Unpickler):
    """Solo clases del modelo del libro: el archivo está en la carpeta de datos, pero un pickle ajeno ejecutaría código."""
    ALLOWED = {("lnc.motor.convert.model", name) for name in ("Book", "Block", "Row")}

    def find_class(self, module, name):
        if (module, name) not in self.ALLOWED:
            raise pickle.UnpicklingError(f"Clase no permitida en el análisis guardado: {module}.{name}")
        return super().find_class(module, name)


def _engine_stamp():
    """Lo que cambia con el motor de análisis: el .exe (cada compilación) o, sin compilar, los .py de lnc/motor."""
    files = [Path(sys.executable)] if getattr(sys, "frozen", False) else \
        sorted(Path(convert.__file__).parents[1].rglob("*.py"))
    return [(f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in files]


def _cached_analysis(pdf, progress, threshold, keep=True):
    """convert.analyze de un PDF, guardado en disco: reabrir el libro en que se trabaja lo analizaba de cero cada vez
    (registro.log: 11 s de media, 89 s el peor). Clave: ruta, tamaño, fecha y contenido del PDF, umbral y versión del motor. keep=False: usa
    el guardado, pero uno nuevo no se guarda."""
    path = Path(pdf)
    if path.suffix.lower() != ".pdf" or not path.is_file():
        return convert.analyze(pdf, progress, threshold=threshold)
    info, source = path.stat(), _identity(path)
    scan = sidefiles.path(path, TAIL)  # lo corregido en «Escaneo y texto…» cambia lo que se lee
    key = repr((str(path.resolve()).lower(), info.st_size, info.st_mtime_ns, source, threshold, _engine_stamp(),
                *([scan.read_bytes()] if scan.is_file() else [])))
    folder = sidefiles.data_dir() / "analisis"
    saved = folder / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".pickle")
    try:
        with saved.open("rb") as f:
            book = _BookUnpickler(f).load()
        os.utime(saved)  # el último abierto es el último en borrarse
        LOG.info("Análisis de «%s» leído del disco", path.name)
        return book
    except FileNotFoundError:
        pass
    except Exception:  # a medio escribir o de otra versión de Python: se analiza otra vez
        LOG.warning("Análisis guardado ilegible de «%s»: se analiza de nuevo", path.name, exc_info=True)
    book = convert.analyze(pdf, progress, threshold=threshold)
    # Con páginas sin leer, se reintentan al reabrir; si el archivo cambió mientras se leía, no es el análisis de esa clave
    if not keep or any(why == OCR_FAILED for *_, why in book.skipped) or _identity(path) != source:
        return book
    try:
        folder.mkdir(parents=True, exist_ok=True)
        part = saved.with_suffix(f".{os.getpid()}.tmp")
        with part.open("wb") as f:
            pickle.dump(book, f, pickle.HIGHEST_PROTOCOL)
        os.replace(part, saved)
        for old in sorted(folder.glob("*.pickle"), key=lambda p: p.stat().st_mtime, reverse=True)[ANALYSES_KEPT:]:
            old.unlink(missing_ok=True)
    except OSError:  # sin sitio o sin permiso: el libro abre igual, sin guardar
        LOG.warning("No se pudo guardar el análisis de «%s»", path.name, exc_info=True)
    return book


CHANGED = "El archivo cambió mientras se leía. Espera a que acabe de copiarse y vuelve a abrirlo."


def _identity(pdf):
    try:
        return identity(pdf)
    except OSError:  # quien lo abre da el motivo
        return ""


def _analyze(pdf, style=False, progress=None):
    """convert.analyze, las ilustraciones repetidas, el informe de calidad y la página del índice impreso, en el
    proceso de trabajo: en la ventana congelaban al abrir (Kage 5: 2,4 s las repetidas; Nageki 1: 0,9 s el informe;
    Strange Grief 1: 0,8 s leer sus 30 primeras páginas buscando el índice). Con style (avisos de estilo
    encendidos) también calcula los ecos y el estilo para que la ventana los reciba ya hechos: en frío, ~1,3 s
    parada en un libro largo."""
    source = _identity(pdf)
    book = _cached_analysis(pdf, progress, _threshold(pdf, _read_review(pdf)))
    if _identity(pdf) != source:
        raise convert.BookError(CHANGED)
    if source:  # la revisión que se guarde es de lo que se leyó, no de lo que haya luego en el disco
        book.source_id, book.source_print = source, fingerprint(pdf)
    # Word / texto: su vista previa es un EPUB escrito aquí; en la ventana congelaba al abrir. Antes de la revisión: el original
    needs_epub_preview = (Path(pdf).is_dir()
                          or str(pdf).lower().endswith((".docx", ".txt", ".md", ".markdown", ".html", ".htm")))
    preview = convert.docx_preview(book) if needs_epub_preview else None
    _fit_review(pdf, book)
    doc = convert.open_pdf(pdf, preview=preview)
    if doc is not None:
        with contextlib.closing(doc):  # la ventana lo abre sin volver a recorrerlo
            shown = {"toc": _toc_page(doc), "jpx": doc.jpx}
    else:
        shown = {"toc": None, "jpx": []}
    if preview:
        shown["docx"] = preview
    report = convert.quality_report(book)
    if style:
        convert.quality_report(book, echoes=True)  # solo para lo que recuerda (report_memos)
    return book, convert.duplicate_images(book), report, convert.report_memos(), shown


analyze = _analyze  # nombre público (el proceso de trabajo registra _analyze)


def _write_options(state, breaks=()):
    """Opciones de write_epub a partir de una revisión, de los campos de la ventana o de lo heredado."""
    lang, style = str(state.get("lang", "es")).strip(), state.get("style")
    font, path = state.get("font"), _font_file(state.get("font_file"))
    rebuild = state.get("epub_style") == EPUB_STYLE_APP
    return {"lang": lang if LANG.fullmatch(lang) else "es",
            "typography": bool(state.get("typography", True)),
            "style": style if style in convert.STYLES or style == convert.ORIGINAL and not rebuild else "Clásico",
            "rebuild_epub": rebuild,
            "separator": convert.separator_choice(str(state.get("separator", "Según el estilo"))),
            "separator_icon": icon if (icon := str(state.get("separator_icon") or "")).startswith("<svg") else "",
            "separator_color": convert.separator_color_value(state.get("separator_color")),
            "shrink": int(state.get("shrink_size") or convert.SHRINK) if state.get("shrink", True) else False,
            "size_budget_mb": max(0, int(state.get("size_budget") or 0)),
            "replacements": [tuple(rule) for rule in state.get("replacements", [])],
            "credits": bool(state.get("credits")), "gray": bool(state.get("gray")), "trim": bool(state.get("trim")),
            "font": font if font in convert.FONTS
            else path if path and Path(path).name == font and Path(path).is_file() else "",
            "epub2": bool(state.get("epub2")), "reading": bool(state.get("reading")), "kepub": bool(state.get("kepub")),
            "horizontal": bool(state.get("horizontal", True)),
            "contents": bool(state.get("contents", True)), "hyphenate": bool(state.get("hyphenate")),
            "toc_style": tcs if (tcs := str(state.get("toc_style", "Clásico"))) in convert.TOC_STYLES else "Clásico",
            "toc_subtitles": bool(state.get("toc_subtitles", True)),
            "toc_title": str(state.get("toc_title") or "").strip() or "Contenido",
            "toc_nav_subtitles": (nav if (nav := str(state.get("toc_nav_subtitles", "Igual que la página")))
                                  in convert.TOC_NAV_CHOICES else "Igual que la página"),
            "toc_heading_align": (aln if (aln := str(state.get("toc_heading_align", "Según el diseño")))
                                  in convert.TOC_ALIGN_CHOICES else "Según el diseño"),
            "toc_sub_layout": (lay if (lay := str(state.get("toc_sub_layout", "Según el diseño")))
                               in convert.TOC_SUB_LAYOUT_CHOICES else "Según el diseño"),
            "toc_sub_style": (sub if (sub := str(state.get("toc_sub_style", "Según el diseño")))
                              in convert.TOC_SUB_STYLE_CHOICES else "Según el diseño"),
            "toc_reading_format": (rfmt if (rfmt := str(state.get("toc_reading_format", "Junto al título")))
                                   in convert.TOC_READING_FORMATS else "Junto al título"),
            "toc_reading_total": bool(state.get("toc_reading_total")),
            "toc_inc_synopsis": bool(state.get("toc_inc_synopsis")),
            "toc_inc_credits": bool(state.get("toc_inc_credits")),
            "toc_inc_front_imgs": bool(state.get("toc_inc_front_imgs", True)),
            "toc_inc_notes": bool(state.get("toc_inc_notes")),
            "full_page": bool(state.get("full_page")),
            "indent_all": bool(state.get("indent_all")), "breaks": list(breaks),
            "synopsis": bool(state.get("synopsis", True)), "endnotes": bool(state.get("endnotes")),
            "note_style": note if (note := str(state.get("note_style", "1"))) in convert.NOTE_STYLES else "1",
            "title_style": ts if (ts := str(state.get("title_style", "Según el estilo"))) in convert.TITLE_STYLES else "Según el estilo",
            "box_style": box if (box := str(state.get("box_style", "Sencillo"))) in convert.BOX_STYLES else "Sencillo",
            "heading_font": _heading_font(state), "logo": _image_file(state.get("logo")),
            "template": convert.clean_template(state.get("template")),
            "title_image": str(state.get("title_image") or ""),
            "alts": {str(k): str(v) for k, v in state["alts"].items()} if isinstance(state.get("alts"), dict) else {},
            "target": design.target_for(state.get("profile", "Personalizado"),
                                        bool(state.get("epub2")), bool(state.get("kepub")))}


def _heading_font(state):
    """Letra de los títulos de write_epub: una de las incluidas o la ruta de la propia si sigue en su sitio."""
    choice = str(state.get("heading_font", ""))
    if choice in convert.HEADING_FONTS:
        return choice
    return _font_file(state.get("heading_font_file")) if choice == HEADING_OWN else ""


def _write_pdf(book, chapters, out, removed, options, size, progress=None):
    """convert.write_pdf en el proceso de trabajo (maquetar un libro largo tarda unos segundos)."""
    return convert.write_pdf(book, chapters, out, size, progress, removed=removed, **options)


def _pdf_options(state):
    """Lo que solo es del PDF, de los campos de la revisión a convert.write_pdf."""
    from lnc.motor.typeset import FOLIO_LABELS
    return {
        "whole_words": bool(state.get("whole_words")),
        "running_headers": bool(state.get("pdf_headers")),
        "mirror_margins": bool(state.get("pdf_mirror")),
        "chapter_start": "recto" if state.get("pdf_recto") else "any",
        "footnote_mode": convert.PDF_NOTES.get(state.get("pdf_notes"), ""),
        "orientation": str(state.get("pdf_orientation") or "Vertical"),
        "custom_width_mm": float(state.get("pdf_width_mm") or 0.0),
        "custom_height_mm": float(state.get("pdf_height_mm") or 0.0),
        "margin_top_mm": float(state.get("pdf_margin_top_mm") or 0.0),
        "margin_bottom_mm": float(state.get("pdf_margin_bottom_mm") or 0.0),
        "margin_inner_mm": float(state.get("pdf_margin_inner_mm") or 0.0),
        "margin_outer_mm": float(state.get("pdf_margin_outer_mm") or 0.0),
        "binding_mm": float(state.get("pdf_binding_mm") or 0.0),
        "font_size_pt": float(state.get("pdf_font_size") or 0.0),
        "line_height": float(state.get("pdf_line_height") or 0.0),
        "folio_position": FOLIO_LABELS.get(state.get("pdf_folio"), ""),
        "header_even": str(state.get("pdf_header_even") or ""),
        "header_odd": str(state.get("pdf_header_odd") or ""),
        "footer_text": str(state.get("pdf_footer") or ""),
    }


def _export_options(options, *more):
    """De las opciones de write_epub, las que valen para exportar a otros formatos."""
    return {name: options[name] for name in ("typography", "replacements", "breaks", "alts", *more) if name in options}


def _write_docx(book, chapters, out, removed, options, progress=None):
    """convert.write_docx en el proceso de trabajo, con la portada del libro si la tiene."""
    book = replace(book, language=options.get("lang") or book.language)
    convert.write_docx(book, chapters, out, removed=removed, progress=progress, include_cover=True,
                       **_export_options(options, "template", "pdf_options"))
    return []


def _write_html(book, chapters, out, removed, options, progress=None):
    """convert.write_html en el proceso de trabajo: con el aspecto elegido para el EPUB."""
    book = replace(book, language=options.get("lang") or book.language)
    convert.write_html(book, chapters, out, removed=removed, progress=progress, include_cover=True,
                       **_export_options(options, "style", "title_style", "box_style", "indent_all", "template"))
    return []


def _write_plugin(book, chapters, out, removed, options, plugin_id, source, progress=None):
    """Un formato que pone un complemento: se escribe el libro en el que pide (source) y él lo convierte. Proceso de trabajo."""
    from lnc.motor import plugins
    with tempfile.TemporaryDirectory(prefix="lnepub-origen-") as temp:
        made = Path(temp) / f"libro.{source}"
        if source == "epub":
            notes = _write_book_epub(book, chapters, made, removed, options, None, progress)[0]
        else:
            notes = (_write_docx if source == "docx" else _write_html)(book, chapters, made, removed, options, progress)
        return notes + plugins.export(plugin_id, made, out, Path(out).suffix.lower())


def _review_summary(pdfs, progress=None):
    """«Libros revisados con esta versión…» en el proceso de trabajo: cada libro con revisión, analizado con esta
    versión y con su revisión encajada como al abrirlo, sin escribir nada. [(nombre, qué pasa)]."""
    rows = []
    for n, pdf in enumerate(pdfs):
        if progress:
            progress(n, len(pdfs))
        saved = _read_review(pdf)
        if not saved:
            continue
        name = Path(pdf).stem
        try:
            book = convert.analyze(pdf, threshold=_threshold(pdf, saved))
            _fit_review(pdf, book)
            state = _review_for(pdf, book)
            if state is None:
                rows.append((name, "su revisión ya no encaja: al abrirlo se aparta en .bak y se conservan título, "
                                   "serie y portada"))
                continue
            before, wanted, done = saved.get("blocks"), len(state.get("edits") or []), len(_replay(book, state))
        except (convert.BookError, OSError, ValueError) as e:
            rows.append((name, f"no se pudo analizar: {e}"))
            continue
        change = ("mismos párrafos que antes" if state.get("blocks") == before
                  else f"análisis distinto ({before} → {state.get('blocks')} bloques), revisión trasladada")
        rows.append((name, f"{change} · {done} de {wanted} cambios aplicados"))
    return rows


def _annotate(book, pdf, out, progress=None):
    """convert.annotate_pdf en el proceso de trabajo: devuelve cuántas notas puso."""
    return convert.annotate_pdf(book, pdf, out, progress)


def _write_text(book, chapters, out, removed, options, markdown=False, progress=None):
    """convert.write_text en el proceso de trabajo; en Markdown, con las ilustraciones en su carpeta."""
    book = replace(book, language=options.get("lang") or book.language)
    convert.write_text(book, chapters, out, markdown=markdown, removed=removed, progress=progress,
                       export_images=markdown, **_export_options(options))
    return []


def _write_checked(book, chapters, out, removed, options, progress=None):
    """write_epub y, en el mismo proceso de trabajo, check_epub: devuelve los problemas del EPUB."""
    problems, _ = _write_book_epub(book, chapters, out, removed, options, None, progress)
    return problems


def _clean_unused(out, selections):
    """Recupera las selecciones de la revisión en el formato del motor."""
    files = [entry for entry in selections if isinstance(entry, str)]
    rules = [(entry["path"], entry["css_selector"]) for entry in selections if isinstance(entry, dict)]
    return any(convert.remove_unused(out, files, rules))


UNUSED_ERRORS = (OSError, zipfile.BadZipFile, zlib.error, ET.ParseError, KeyError, StopIteration, ValueError,
                 NotImplementedError, RuntimeError)


def _unused_listing(out, files=(), rules=()):
    """«Archivos sin uso», en el proceso de trabajo: quita lo elegido y vuelve a leer el EPUB. Devuelve (quitados,
    informe, tamaños, error): con error, informe None; lo ya quitado se cuenta igual (el EPUB cambió)."""
    removed = ([], [])
    try:
        if files or rules:
            removed = convert.remove_unused(out, files, rules)
        report = convert.unused_files(out)
        with zipfile.ZipFile(out) as z:
            sizes = {info.filename: info.file_size for info in z.infolist()}
    except UNUSED_ERRORS as error:
        return removed, None, {}, str(error) or type(error).__name__
    return removed, report, sizes, ""


def _write_book_epub(book, chapters, out, removed, options, unused_removed, progress=None):
    """Valida la salida limpia y calcula el recuento para el diálogo del libro."""
    firsts = convert.write_epub(book, chapters, out, removed=removed, progress=progress, **options)
    report_errors = UNUSED_ERRORS
    problems = ["EPUB 2 no admite el HTML del EPUB original: el libro se rehízo con el aspecto de la app."
                ] if book.origin and options.get("epub2") else []
    denied = {**convert.restricted_font_options(options.get("font"), options.get("heading_font")),
              **getattr(firsts, "restricted_fonts", {})}
    problems += [f"La fuente «{family}» no permite ir dentro de un EPUB: lleva otra en su lugar."
                 for family in sorted(set(denied.values()), key=str.casefold)]
    if unused_removed:
        try:
            _clean_unused(out, unused_removed)
        except report_errors:
            problems.append("No se pudo reaplicar la limpieza de archivos sin uso.")
    budget = options.get("size_budget_mb") or 0
    size = Path(out).stat().st_size if budget else 0
    if budget and size > budget * artwork.MB:  # lo que pesa el archivo ya cerrado, no lo calculado
        weight, limit = (n.replace(".", ",") for n in (f"{size / artwork.MB:.2f}", f"{budget:g}"))
        problems.insert(0, f"Pesa {weight} MB: ni con las imágenes al mínimo baja de {limit} MB.")
    problems.extend(convert.check_epub(out))
    total = 0
    if unused_removed is not None:
        with contextlib.suppress(*report_errors):
            unused = convert.unused_files(out)
            # la hoja es la de la app, con 54 reglas sin uso en cada libro: solo las del usuario. En una hoja entera
            # (FULL_CSS) las suyas no se distinguen de las de la app
            if not book.origin or options.get("rebuild_epub") or options.get("epub2"):
                own = " ".join("".join(css for css in (book.css_overrides or {}).values()
                                       if not css.startswith(convert.FULL_CSS)).split())
                unused["rules"] = [(name, rule) for name, rule in unused["rules"] if " ".join(rule.split()) in own]
            total = sum(map(len, unused.values()))
    return problems, total


def cover_block(choice, blocks, before=()):
    """El bloque de la ilustración elegida como portada, por su image_key: el sitio cambia al editar. before: los del
    análisis, por si la lámina se quitó del texto. Un número es su sitio en blocks (revisiones de antes, o la ventana)."""
    if isinstance(choice, int):
        found = blocks[choice:choice + 1]
    else:
        found = (b for b in (*blocks, *before) if b.kind == "image" and b.image and convert.image_key(b.image) == choice)
    block = next(iter(found), None)
    if block is None or block.kind != "image" or not block.image:
        raise convert.BookError("La ilustración elegida como portada ya no está en el libro.")
    return block


def _cover_image(doc, choice, book=None, before=()):
    """Portada elegida: ("page", n) es una página del PDF (desde 0); ("file", ruta), una imagen; ("image", clave), una
    ilustración (cover_block, con before); ("text", ""), la dibujada con los datos del libro."""
    kind, value = choice
    if kind == "text":
        return convert.text_cover(book, style=value or "Clásico")
    if kind == "page":
        if doc is None:
            raise convert.BookError("Este formato no tiene páginas fijas para tomar como portada.")
        return convert._render(doc[value], crop=True)
    if kind == "image":
        return cover_block(value, book.blocks, before).image
    if _network_path(value):
        raise convert.BookError("La imagen está en una carpeta de red: cópiala al equipo y elígela desde ahí.")
    return convert.load_cover(value)


def _all_caps(titles):
    """Los títulos vienen en MAYÚSCULAS (Re Zero 1): al menos 4 de cada 5."""
    titles = [t for t in titles if any(c.isalpha() for c in t)]
    return bool(titles) and sum(t.isupper() for t in titles) >= 0.8 * len(titles)


def _prepare(pdf, options, epub_style=""):
    """Un PDF listo para escribir sin pasar por la ventana: con su revisión guardada si la hay y, si no,
    con lo detectado y los datos heredados de otro tomo de la serie (options: las opciones de la ventana
    para los PDF sin revisión). Devuelve (book, chapters, removed, state); state["_stale"]: tiene una revisión, pero
    ya no encaja con el libro (es de otra versión del archivo) y no se ha aplicado. epub_style: el diseño de un EPUB, por
    encima del de su revisión o su serie."""
    source = _identity(pdf)
    book = convert.analyze(pdf, threshold=_threshold(pdf, _read_review(pdf)))
    _fit_review(pdf, book)
    state, original = _review_for(pdf, book), list(book.blocks)
    if _identity(pdf) != source:  # la revisión sería de un archivo y los párrafos, de otro
        raise convert.BookError(CHANGED)
    stale = not state and _review_path(pdf).exists()
    if state:
        _replay(book, state)
        rows = dict(state["rows"])
        for k, kind in _new_row_kinds(book, rows).items():
            rows[str(k)] = [kind, _block_title(book.blocks[k])]
        chapters, removed, breaks = _plan(book, dict(sorted(rows.items(), key=lambda row: int(row[0]))))
    else:
        inherited = inherited_for(pdf, book)
        # como la ventana: el idioma que declara el libro (EPUB, MOBI, FB2) antes que el de las opciones
        state = {**options, **(epub_look({**options, **inherited}) if book.origin else {}),
                 **({"lang": book.language} if book.language else {}), **inherited}
        state["author"] = book.author or state.get("author", "")
        book.named_styles = convert.clean_named_styles(state.get("named_styles"))
        chapters = [(k, _block_title(book.blocks[k])) for k in book.candidates]
        removed, breaks = convert.link_sections(book), []
        for k in convert.duplicate_images(book):
            book.blocks[k].keep = False
        heads = [k for k, b in enumerate(book.blocks) if b.kind == "heading"]
        if state.get("autocase") and _all_caps([convert._plain(book.blocks[k]) for k in heads]):
            words = convert.body_words(book)
            chapters = [(k, convert.spanish_case(t, words)) for k, t in chapters]
            for k in heads:
                book.blocks[k].html = html.escape(convert.spanish_case(convert._plain(book.blocks[k]), words))
    if book.origin and epub_style and state.get("epub_style", EPUB_STYLE_ORIGINAL) != epub_style:
        state.update(switch_epub_style(state, epub_style, {**FIELD_DEFAULTS, **options}))
        book.css_overrides = state["css_overrides"]
    for name in BOOK_FIELDS:
        if name in state:
            setattr(book, name, str(state[name]).strip())
    state["_cover_lost"] = False
    if state.get("cover"):
        try:
            doc = convert.open_pdf(pdf)
            with contextlib.closing(doc) if doc is not None else contextlib.nullcontext():
                book.cover = _cover_image(doc, state["cover"], book, original)
        except Exception as error:  # el archivo ya no existe o no se lee: se queda la del original, y se dice
            LOG.warning("Portada elegida de «%s»: %s", Path(pdf).name, error)
            state["_cover_lost"] = True
    state["_breaks"], state["_stale"] = breaks, stale
    return book, chapters, removed, state


STALE = "Su revisión guardada ya no encaja con el libro: sale sin tus correcciones."
COVER_LOST = "No se encontró la portada elegida: sale con la del libro."


def stale_notes(state, out, source=None):
    """Los avisos de un libro de _prepare al que le falta algo de su revisión. Si ya no encaja y out existe, BookError:
    puede ser el que llevaba las correcciones, y el nuevo saldría sin ellas. source: el tomo que hay que nombrar."""
    label = f"{Path(source).name}: " if source else ""
    lost = [label + COVER_LOST] if state["_cover_lost"] else []
    if not state["_stale"]:
        return lost
    if out and Path(out).exists():
        raise convert.BookError(
            f"{label}su revisión guardada ya no encaja con el libro y «{Path(out).name}» puede llevar tus correcciones: "
            "no se ha tocado. Abre el libro en la ventana para revisarlo, o cambia de nombre ese archivo.")
    return [label + STALE, *lost]


def unread_notes(book, source=None):
    """Los avisos de páginas que el OCR no pudo leer, que el PDF trae dañadas o con gráficos que Word no guarda como imagen: el
    libro sale, pero le falta eso."""
    name = f"{Path(source).name}: " if source else ""
    pages, damaged, drawings = ([str(page) for page, _, why in book.skipped if why == reason] for reason in (OCR_FAILED, DAMAGED, WORD_DRAWING))
    notes = [f"{name}El OCR no pudo leer {convert.counted(len(pages), 'página')} "
             f"({', '.join(pages)}): están como ilustración. Repite para volver a intentarlo."] if pages else []
    if drawings:
        notes.append(f"{name}{convert.counted(len(drawings), 'gráfico')} o SmartArt de Word sin incluir (página "
                     f"{', '.join(dict.fromkeys(drawings))}). Pégalos en Word como imagen y repite.")
    return notes + ([f"{name}El PDF tiene {convert.counted(len(damaged), 'página')} con daños ({', '.join(damaged)}) y falta "
                     "texto. Vuelve a descargarlo."] if damaged else [])


def _batch_out(pdf, kepub, saved=()):
    """El EPUB que escribe _batch: junto al libro o, si está en saved («Regenerar desfasados»), encima del que el tomo ya
    tiene en otra carpeta: es el que mira la biblioteca, y seguía desfasado."""
    made = volume_epub(pdf) if str(pdf) in saved else None
    if made and made.is_file() and made.name.lower().endswith(".kepub.epub") == bool(kepub) \
            and not sidefiles.same_file(made, pdf):
        return str(made)
    return _epub_name(_out(pdf), kepub)


def _batch_partials(pdfs, saved=()):
    """Los EPUB a medio escribir que _batch puede dejar junto a cada PDF (normal o KEPUB, según su revisión)."""
    return [convert.partial_path(_batch_out(pdf, kepub, saved)) for pdf in pdfs for kepub in (False, True)]


def _batch_sources(paths):
    """Elige un original por destino y reconoce las salidas de los originales elegidos. Entre dos con el mismo destino
    gana el que tiene revisión: el Word exportado junto a su PDF dejaba fuera el PDF y sus correcciones."""
    formats = (".epub", ".azw3", ".mobi", ".azw", ".fb2", ".fb2.zip", ".docx", ".pdf")

    def key(path):
        return os.path.normcase(os.path.abspath(path))

    targets = {path: key(_epub_name(_out(path), False)) for path in paths}

    def order(path):
        priority = next((n for n, ext in enumerate(formats) if str(path).lower().endswith(ext)), len(formats))
        # Una salida que también sea un EPUB de entrada se genera antes de su versión «(LNC)».
        return len(targets[path]), not _review_path(path).exists(), priority

    chosen, outputs, omitted, generated = {}, set(), [], set()
    for path in sorted(targets, key=order):
        target = targets[path]
        if key(path) in outputs:
            generated.add(path)
        elif target in chosen:
            omitted.append((path, chosen[target]))
        else:
            chosen[target] = path
            outputs.update((target, _epub_name(target, True)))
    return [path for path, target in targets.items() if chosen.get(target) == path], omitted, generated


def _batch(pdfs, options, saved=(), progress=None):
    """Convierte varios PDF, cada uno junto a su EPUB (ver _prepare; saved: ver _batch_out). Devuelve [(nombre del PDF,
    error o "", problemas del EPUB según check_epub)]."""
    pdfs, omitted, _ = _batch_sources(pdfs)
    for source, chosen in omitted:
        LOG.warning("Se omitió «%s» porque comparte la salida EPUB con «%s»", Path(source).name, Path(chosen).name)
    results = []
    for n, pdf in enumerate(pdfs):
        try:
            book, chapters, removed, state = _prepare(pdf, options)
            written = _write_options(state, state["_breaks"])
            out = _batch_out(pdf, written["kepub"], saved)
            notes = stale_notes(state, out) + unread_notes(book)
            # lo quitado con «Archivos sin uso» se vuelve a quitar, como al generar desde la ventana
            problems, _ = _write_book_epub(book, chapters, out, removed, written,
                                           unused_entries(state.get("unused_removed")) or None)
            results.append((Path(pdf).name, "", notes + problems))
        except Exception as e:
            results.append((Path(pdf).name, str(e) or type(e).__name__, []))
        if progress:
            progress(n + 1, len(pdfs))
    return results


WATCH_MS = 10_000  # cada cuánto se mira la carpeta vigilada


def _ready(folder, sizes, skip):
    """PDF de la carpeta vigilada listos para convertir: sin EPUB, fuera de skip y con el mismo tamaño
    que en la vuelta anterior (si cambia, aún se está copiando o descargando).
    Devuelve (listos, {pdf: tamaño} para la vuelta siguiente)."""
    ready, now = [], {}
    for pdf in _sources(folder):
        if str(pdf) in skip or _has_epub(pdf):
            continue
        try:
            now[str(pdf)] = size = pdf.stat().st_size
        except OSError:
            continue
        if size and sizes.get(str(pdf)) == size:
            ready.append(str(pdf))
    return ready, now


def join(pdfs, options, title="", progress=None, *, out=None):
    """Los tomos, en el orden dado y cada uno con su revisión, en un solo libro (convert.combine). Devuelve lo mismo que
    _prepare, con el state del primer tomo y los reemplazos y descripciones de ilustración de todos, y los avisos."""
    parts, states, notes = [], [], []
    for n, pdf in enumerate(pdfs):
        book, chapters, removed, state = _prepare(pdf, options)
        parts.append((book, chapters, removed, state["_breaks"]))
        states.append(state)
        if n:
            state["_cover_lost"] = False  # el recopilatorio lleva la portada del primer tomo
        notes += stale_notes(state, out, pdf) + unread_notes(book, pdf)
        if progress:
            progress(n + 1, len(pdfs) + 1)
    first, last = parts[0][0], parts[-1][0]
    title = title or (f"{first.series} - Volúmenes {first.volume}-{last.volume}"
                      if first.series and first.volume and last.volume else f"{first.title} (recopilatorio)")
    if any(book.origin for book, *_ in parts):
        notes.append("El recopilatorio no admite el HTML de los EPUB originales: se rehicieron con el aspecto de la app.")
    book, chapters, removed, breaks = convert.combine(parts, title)
    state, written = states[0], [_write_options(state) for state in states]
    # salía con el aspecto de su EPUB, que aquí no llega: el de un libro nuevo
    if first.origin and state.get("epub_style") != EPUB_STYLE_APP:
        state = {**options, **{k: v for k, v in state.items() if EPUB_DEFAULTS.get(k) != v}}
    state = {**state, "_breaks": breaks, "unused_removed": None,
             "replacements": list(dict.fromkeys(rule for one in written for rule in one["replacements"])),
             "alts": {k: v for one in written for k, v in one["alts"].items()}}
    return book, chapters, removed, state, notes


def _omnibus(pdfs, out, options, progress=None):
    """Recopilatorio: los tomos, en el orden dado, en un solo EPUB (ver join). Las opciones son las de la ventana; los
    datos del libro, los del primer tomo. Devuelve los problemas del EPUB."""
    book, chapters, removed, state, notes = join(pdfs, options, progress=progress, out=out)
    rules = dict.fromkeys(map(tuple, [*(options.get("replacements") or []), *state["replacements"]]))
    written = _write_options({**options, "alts": state["alts"], "replacements": list(rules)}, state["_breaks"])
    problems = _write_checked(book, chapters, out, removed, written)
    if progress:
        progress(len(pdfs) + 1, len(pdfs) + 1)
    return notes + problems
