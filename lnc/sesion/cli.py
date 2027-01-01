"""Interfaz de línea de comandos (sin interfaz gráfica ni Qt) para automatización y conversión por lotes. Vive en
sesion y no en motor porque aplica temas y comprueba series como la ventana, con lo que ya hay aquí."""

import argparse
import json
import sys
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import ParseError

import pymupdf

from lnc.motor import convert, design, faithful, series
from lnc.util import sidefiles, updater

from .conversion import (_batch_sources, _export_options, _pdf_options, _prepare, _write_book_epub, _write_docx,
                         _write_html, _write_options, _write_pdf, join, stale_notes,
                         unread_notes)
from .paths import _join_session
from .fields import EPUB_STYLE_APP, EPUB_STYLE_ORIGINAL
from .review import _review_path, book_data, issue_key, series_data, unused_entries
from .series import audit

CLI_COMMANDS = frozenset({"convertir", "lote", "calidad", "omnibus", "receta", "--ayuda", "-h", "--help", "--version"})

# Nombre corto en la línea de comandos -> perfil de convert.OUTPUT_PROFILES (la misma tabla que la ventana)
PROFILES = {"movil": "Móvil", "tinta": "E-reader de tinta", "tablet": "Tablet", "kindle": "Kindle", "kobo": "Kobo",
            "antiguo": "Lector antiguo (EPUB 2)"}

OUT_EXTS = {"epub": ".epub", "kepub": ".kepub.epub", "epub2": ".epub", "pdf": ".pdf", "docx": ".docx", "html": ".html",
            "md": ".md", "txt": ".txt"}
EPUBS = (None, "epub", "kepub", "epub2")  # None: sin --formato, el EPUB que diga la revisión del libro
UNREVIEWED = {"synopsis": False}  # de _prepare, para un libro sin revisión; lo demás, los valores de fábrica
# Lo que un tema decide de write_epub: con --estilo a secas, el resto se queda como estaba
THEMED = ("style", "title_style", "font", "heading_font", "indent_all", "hyphenate", "box_style", "separator",
          "separator_color", "separator_icon", "toc_style", "toc_heading_align", "toc_sub_layout", "toc_sub_style",
          "toc_reading_format", "template")


def console():
    """Salida legible: el .exe es de ventana (sin consola), así que escribe en la del cmd que lo lanzó; y en UTF-8
    cuando va a un archivo o una tubería, que si no salen mal las tildes. Solo desde main.py: cambia sys.stdout."""
    if sys.platform == "win32" and sys.stdout is None:
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            sys.stdout = open("CONOUT$", "w", encoding="utf-8")  # noqa: SIM115 (vive lo que el proceso)
            sys.stderr = open("CONOUT$", "w", encoding="utf-8")  # noqa: SIM115
            print()  # el cmd ya mostró su indicador: la salida empieza en la línea siguiente
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def is_cli_argv(argv):
    """True si los argumentos piden un subcomando CLI sin abrir la ventana Qt."""
    return bool(argv) and argv[0] in CLI_COMMANDS


def _default_output(src, fmt=None, kepub=False, out_dir=None):
    src = Path(src)
    ext = ".kepub.epub" if kepub and fmt in EPUBS else OUT_EXTS[fmt or "epub"]
    # misma extensión que el original (EPUB a EPUB, Word a Word): « (LNC)» para no pisarlo
    stem = src.stem + " (LNC)" if src.is_file() and src.suffix.lower() == "." + ext.rsplit(".", 1)[1] else src.stem
    return (Path(out_dir) if out_dir else src.parent) / (stem + ext)


def _own_export(path):
    """¿Lo sacó la app y nadie lo ha revisado después? Lo llevan escrito el EPUB, el PDF y el Word; de un texto no se sabe."""
    if _review_path(path).exists() or series.files.in_cloud(path):  # abrirlo lo descargaría
        return False
    kind = path.suffix.lower()
    if kind == ".docx":
        return series.files.exported_volume(path) is not None
    try:
        if kind == ".pdf":
            with pymupdf.open(path) as doc:
                return doc.metadata["creator"] == sidefiles.APP_NAME
        if kind == ".epub":
            with zipfile.ZipFile(path) as z:
                _, opf, *_ = faithful.package(z)
            return any(e.tag.rsplit("}", 1)[-1] == "meta" and e.get("name") == "generator"
                       and e.get("content", "").startswith(sidefiles.APP_NAME + " ") for e in opf.iter())
    except (OSError, ValueError, KeyError, StopIteration, RuntimeError, ParseError, zipfile.BadZipFile):
        pass  # dañado: no se sabe de quién es, así que no se pisa
    return False


def _output_path(src, fmt, kepub, out_dir, taken):
    """Dónde sale src sin pisar un original con su nombre. taken: los libros de entrada y lo ya escrito en este lote."""
    target = _default_output(src, fmt, kepub, out_dir)
    if not target.exists() or _own_export(target) and not any(sidefiles.same_file(target, p) for p in (src, *taken)):
        return target
    ext = ".kepub.epub" if target.name.lower().endswith(".kepub.epub") else target.suffix
    stem = target.name.removesuffix(ext).removesuffix(" (LNC)")
    free, n = target.with_name(stem + " (LNC)" + ext), 1
    # « (LNC)» es la marca de la app: lo que sacó otro día se renueva, salvo que se haya abierto y revisado o, donde se
    # puede saber, que sea de otro
    while (_review_path(free).exists() or any(sidefiles.same_file(free, p) for p in (src, *taken))
           or free.exists() and free.suffix.lower() in (".epub", ".pdf", ".docx") and not _own_export(free)):
        n += 1
        free = target.with_name(f"{stem} {n} (LNC){ext}")
    return free


def _theme(text):
    """Las opciones de write_epub de un tema: uno de la galería, por su nombre, o un archivo .lnstyle."""
    name = next((n for n in design.GALLERY if series.series_id(n) == series.series_id(text)), None)
    if name:
        theme = design.gallery_theme(name)
    elif text.lower().endswith(".lnstyle"):
        theme, missing, _ = design.import_theme(text)
        if missing:
            print(f"AVISO: este equipo no tiene las letras del tema: {', '.join(missing)}.", file=sys.stderr)
    else:
        raise convert.BookError(f"No hay ningún tema «{text}». Vale la ruta de un archivo .lnstyle o uno de estos: "
                                f"{', '.join(design.GALLERY)}.")
    options = _write_options(design.theme_to_options(theme))
    return {k: options[k] for k in THEMED}


def _asked(args):
    """Lo que la orden cambia de un libro, como opciones de write_epub: el tema y, por encima, lo que se dijo aparte."""
    if args.tema and args.formato in ("docx", "md", "txt"):
        raise convert.BookError("Un tema solo cambia el EPUB, el PDF y la página web: quita --tema o elige otro formato.")
    if args.peso_mb and args.formato not in EPUBS:
        raise convert.BookError("El peso máximo solo vale para EPUB: quita --peso-mb o elige otro formato.")
    apart = {"style": args.estilo, "indent_all": args.sangria_todos, "lang": args.idioma, "size_budget_mb": args.peso_mb}
    return {**(_theme(args.tema) if args.tema else {}), **{name: value for name, value in apart.items() if value},
            **({"typography": False} if args.sin_tipografia else {}),
            **({"rebuild_epub": args.estilo_epub == "app"} if getattr(args, "estilo_epub", None) else {})}


def _options(state, fmt=None, profile=None, asked=None):
    """Opciones de write_epub para un libro de _prepare: las de su revisión y, por encima, solo lo de la orden."""
    chosen = convert.OUTPUT_PROFILES.get(PROFILES.get(profile), {})
    state = {**state, **chosen}  # como al elegir el perfil en la ventana
    if chosen:
        state["profile"] = PROFILES[profile]
    if fmt is not None:
        state |= {kind: fmt == kind for kind in ("kepub", "epub2")}
    options = {**_write_options(state, state["_breaks"]), **(asked or {})}
    options["hyphenate"] = options["hyphenate"] or chosen.get("hyphenate", False)
    return options


def _write(book, chapters, removed, state, target, options, fmt=None, pdf_size=None):
    """Escribe el libro en el formato pedido. Devuelve los avisos."""
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    if fmt == "docx":
        size = pdf_size or state.get("pdf_size")
        options = dict(options, pdf_options={**options, **_pdf_options(state), "size": size if size in convert.PDF_SIZES else "A5"})
    if fmt in ("docx", "html"):
        return (_write_docx if fmt == "docx" else _write_html)(book, chapters, target, removed, options)
    if fmt in ("txt", "md"):
        convert.write_text(book, chapters, target, markdown=(fmt == "md"), removed=removed, **_export_options(options))
        return []
    if fmt == "pdf":
        size = pdf_size or state.get("pdf_size")
        return _write_pdf(book, chapters, target, removed, {**options, **_pdf_options(state)},
                          size if size in convert.PDF_SIZES else "A5")
    problems, _ = _write_book_epub(book, chapters, target, removed, options,
                                   unused_entries(state.get("unused_removed")) or None)
    return problems


def _convert_one(src, out=None, fmt=None, profile=None, asked=None, pdf_size=None, out_dir=None, taken=()):
    """Convierte un libro con su revisión, si la tiene, como «Convertir carpeta…». Devuelve (archivo, avisos)."""
    if out and sidefiles.same_file(out, src):
        raise convert.BookError(f"La salida «{Path(out).name}» es el archivo original: elige otro nombre con -o.")
    rebuild = (asked or {}).get("rebuild_epub")
    book, chapters, removed, state = _prepare(
        src, UNREVIEWED, "" if rebuild is None else EPUB_STYLE_APP if rebuild else EPUB_STYLE_ORIGINAL)
    options = _options(state, fmt, profile, asked)
    target = Path(out) if out else _output_path(src, fmt, options["kepub"], out_dir, taken)
    notes = stale_notes(state, target) + unread_notes(book)
    return target, notes + _write(book, chapters, removed, state, target, options, fmt, pdf_size)


def _common(args):
    """Lo que comparten los subcomandos que escriben un libro. Se comprueba antes de convertir nada."""
    return {"fmt": args.formato, "profile": args.perfil, "asked": _asked(args), "pdf_size": args.tamano_pdf}


def _done(text, problems):
    print(f"OK: {text}")
    for p in problems:
        print(f"  AVISO: {p}")


def _check_series(folder):
    """Lo que no cuadra entre los tomos revisados de la carpeta, como en «Coherencia y canon» de la ventana."""
    found = series.discover_series((), (folder,))
    if not found:
        print("Serie: ningún tomo de la carpeta tiene una revisión con su «Serie»; no hay nada que comparar.")
    for name in [record.name for record in found]:
        record, issues, unread = audit(name, (), folder, deep=True)
        print(f"Serie «{record.name}» ({convert.counted(len(record.volumes), 'tomo')}): {series.summary(issues)}")
        for issue in issues:
            print(f"  [{issue.severity}] {' · '.join(filter(None, (issue.volume_label, issue.summary)))}")
        if unread:
            print(f"  Sin leer el texto de {convert.counted(unread, 'tomo')}: sus nombres no se han comparado.")


def _cmd_convertir(args):
    _done(*_convert_one(args.entrada, out=args.salida, **_common(args)))
    return 0


def _batch_files(folder, fmt):
    """Los originales de la carpeta, sin lo que la app sacó de ellos. Devuelve (libros, omitidos), como _batch_sources."""
    texts = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in convert.TEXT_EXTS]
    found = [f for f in sorted({*series.sources(folder, include_outputs=True), *texts})
             if not f.stem.endswith(" (LNC)") and not f.name.lower().endswith(".kepub.epub")]
    stems = Counter(f.stem.casefold() for f in found)
    ext = "." + OUT_EXTS[fmt or "epub"].rsplit(".", 1)[1]
    # Junto a otro libro de su nombre, lo que lleva la marca de la app es la salida de un lote anterior. Un texto no la
    # lleva: se toma por salida el que ya tiene el formato pedido
    found = [f for f in found if stems[f.stem.casefold()] == 1 or not (
        _own_export(f) or f.suffix.lower() == ext and ext in convert.TEXT_EXTS)]
    chosen, omitted, generated = _batch_sources(found)
    return [f for f in found if f in chosen or f in generated], omitted


def _cmd_lote(args):
    folder = Path(args.carpeta)
    if not folder.is_dir():
        print(f"Error: «{folder}» no es una carpeta.", file=sys.stderr)
        return 1
    files, omitted = _batch_files(folder, args.formato)
    if not files:
        print("No se encontraron archivos compatibles en la carpeta.", file=sys.stderr)
        return 1
    common, errors = _common(args), 0
    if args.comprobar_serie:
        _check_series(folder)
    for f, chosen in omitted:
        print(f"OMITIDO: {f.name}: saldría con el mismo nombre que {chosen.name}.")
    taken = list(files)
    for f in files:
        try:
            target, problems = _convert_one(f, out_dir=args.salida, taken=taken, **common)
            taken.append(target)
            _done(f"{f.name} -> {target.name}", problems)
        except Exception as e:
            errors += 1
            print(f"ERROR: {f.name}: {e}", file=sys.stderr)
    return 1 if errors else 0


def _cmd_calidad(args):
    book, chapters, _, state = _prepare(args.entrada, UNREVIEWED)
    # Como App.report_args, con lo que guarda la revisión; los ajustes de la ventana no cambian la salida de la orden
    own, ignored = series_data(state, {"words": [], "glossary": []}), book_data(state)["ignored"]
    issues = [i for i in convert.quality_report(
        book, glossary=tuple(own["glossary"]), lang=_write_options(state)["lang"], known=tuple(own["words"]),
        titles=tuple(title for _, title in chapters), chapters=tuple(k for k, _ in chapters)) if issue_key(i) not in ignored]
    if args.json:
        payload = {
            "titulo": book.title,
            "bloques": len(book.blocks),
            "capitulos": len(chapters),
            "avisos": [{"tipo": i.kind, "nivel": i.level, "pagina": i.page, "titulo": i.title,
                        "problema": i.problem, "solucion": i.solution} for i in issues],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"{book.title}: {len(chapters)} capítulos · {len(issues)} avisos")
        for i in issues:
            print(f"  [{i.level}] p.{i.page} · {i.title}: {i.problem}")
    return 0


def _cmd_omnibus(args):
    if any(sidefiles.same_file(args.salida, src) for src in args.entradas):
        raise convert.BookError("La salida es uno de los tomos de entrada: elige otro nombre con -o.")
    common = _common(args)
    size = common.pop("pdf_size")
    book, chapters, removed, state, notes = join(args.entradas, UNREVIEWED, args.titulo, out=args.salida)
    _done(args.salida, notes + _write(book, chapters, removed, state, args.salida, _options(state, **common),
                                      args.formato, size))
    return 0


def _megabytes(text):
    try:
        size = float(text.replace(",", "."))
    except ValueError:
        size = 0
    if not 0 < size < 10_000:
        raise argparse.ArgumentTypeError(f"«{text}» no es un peso en MB")
    return size


def build_parser():
    parser = argparse.ArgumentParser(
        prog="LightScriptor", description="Conversor editorial de novelas ligeras (CLI).",
        # el .exe es de ventana: cmd no espera a que acabe y su indicador se mezcla con la salida
        epilog="Con LightScriptor.exe, en cmd: start /wait LightScriptor.exe convertir libro.pdf; "
               "en PowerShell: Start-Process -Wait -NoNewWindow LightScriptor.exe 'convertir','libro.pdf'.")
    parser.add_argument("--version", action="store_true", help="Muestra la versión instalada.")
    sub = parser.add_subparsers(dest="cmd")

    def add_common(p):
        p.add_argument("--formato", "--export", choices=tuple(OUT_EXTS), default=None,
                       help="Formato de salida; por defecto EPUB, o KEPUB o EPUB 2 si lo dice la revisión.")
        p.add_argument("--tamano-pdf", default=None, choices=list(convert.PDF_SIZES),
                       help="Tamaño de página para salida PDF; por defecto el de la revisión o A5.")
        p.add_argument("--perfil", choices=tuple(PROFILES), default=None, help="Lector para el que se prepara.")
        p.add_argument("--tema", "--theme", metavar="TEMA",
                       help=f"Tema de diseño: un archivo .lnstyle o uno de la galería ({', '.join(design.GALLERY)}).")
        p.add_argument("--estilo", default=None,
                       help="Estilo base; por defecto el del tema, el de la revisión o «Clásico».")
        p.add_argument("--peso-mb", "--budget-mb", type=_megabytes, default=0, metavar="MB",
                       help="Peso máximo del EPUB: si no cabe, las ilustraciones ceden lo justo.")
        p.add_argument("--idioma", default=None, help="Idioma del libro; por defecto el suyo o «es».")
        p.add_argument("--sin-tipografia", action="store_true", help="Sin limpieza de comillas, rayas y espacios.")
        p.add_argument("--sangria-todos", action="store_true", help="Sangría también tras título y separador.")

    p_conv = sub.add_parser("convertir", help="Convierte un libro a EPUB, PDF, Word, página web, Markdown o TXT.")
    p_conv.add_argument("entrada", help="Archivo PDF, EPUB, DOCX, MOBI, AZW, AZW3, FB2, TXT, MD, HTML o "
                                        "carpeta de capítulos.")
    p_conv.add_argument("-o", "--salida", default=None, help="Ruta del archivo de salida.")
    add_common(p_conv)

    p_lote = sub.add_parser("lote", help="Convierte todos los libros compatibles de una carpeta, cada uno con su "
                                         "revisión, y reemplaza sus EPUB.")
    p_lote.add_argument("carpeta", help="Carpeta de origen.")
    p_lote.add_argument("-o", "--salida", default=None, help="Carpeta de destino.")
    p_lote.add_argument("--comprobar-serie", "--check-series", action="store_true",
                        help="Antes de convertir, dice qué no cuadra entre los tomos ya revisados: nombres, términos, "
                             "diseño y numeración.")
    add_common(p_lote)

    for p in (p_conv, p_lote):  # un recopilatorio siempre se rehace
        p.add_argument("--estilo-epub", choices=("original", "app"), default=None,
                       help="Con un EPUB de entrada: «original» conserva su diseño y «app» lo rehace con el de la "
                            "aplicación; por defecto, lo que diga su revisión, o el original.")

    p_cal = sub.add_parser("calidad", help="Ejecuta el informe de calidad sin abrir la ventana.")
    p_cal.add_argument("entrada", help="Libro a analizar.")
    p_cal.add_argument("--json", action="store_true", help="Devuelve el resultado en formato JSON.")

    p_omn = sub.add_parser("omnibus", help="Une varios tomos en un único recopilatorio.")
    p_omn.add_argument("entradas", nargs="+", help="Libros de entrada en orden.")
    p_omn.add_argument("-o", "--salida", required=True, help="Archivo de salida.")
    p_omn.add_argument("--titulo", default="", help="Título del recopilatorio.")
    add_common(p_omn)
    from .recipes import command  # las recetas usan este módulo
    command.add_parser(sub)
    return parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--ayuda" in argv:
        argv = ["-h" if a == "--ayuda" else a for a in argv]
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        print(f"LightScriptor {updater.APP_VERSION}")
        return 0
    _join_session()  # un lote largo: que otra ventana no barra sus temporales
    try:
        if args.cmd == "convertir":
            return _cmd_convertir(args)
        if args.cmd == "lote":
            return _cmd_lote(args)
        if args.cmd == "calidad":
            return _cmd_calidad(args)
        if args.cmd == "omnibus":
            return _cmd_omnibus(args)
        if args.cmd == "receta":
            from .recipes import command
            return command.run(args)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    parser.print_help()
    return 0
