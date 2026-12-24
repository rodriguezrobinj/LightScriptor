"""Interfaz de línea de comandos (sin interfaz gráfica ni Qt) para automatización y conversión por lotes."""

import argparse
import json
import sys
from pathlib import Path

from lnc.motor import convert, design
from lnc.util import updater

CLI_COMMANDS = frozenset({"convertir", "lote", "calidad", "omnibus", "--ayuda", "-h", "--help", "--version"})

# Nombre corto en la línea de comandos -> perfil de convert.OUTPUT_PROFILES (la misma tabla que la ventana)
PROFILES = {"movil": "Móvil", "tinta": "E-reader de tinta", "tablet": "Tablet", "kindle": "Kindle", "kobo": "Kobo",
            "antiguo": "Lector antiguo (EPUB 2)"}

SOURCE_EXTS = (".pdf", ".docx", ".txt", ".md", ".markdown", ".html", ".htm", ".epub")
OUT_EXTS = {"epub": ".epub", "kepub": ".kepub.epub", "epub2": ".epub", "pdf": ".pdf", "docx": ".docx", "md": ".md",
            "txt": ".txt"}


def _profile(name):
    """Opciones de write_epub del perfil: shrink es el lado mayor en píxeles, o False sin reducir."""
    p = convert.OUTPUT_PROFILES.get(PROFILES.get((name or "").lower(), ""), {})
    return {"gray": p.get("gray", False), "shrink": (p.get("shrink_size") or convert.SHRINK) if p.get("shrink", True)
            else False, "epub2": p.get("epub2", False), "kepub": p.get("kepub", False),
            "hyphenate": p.get("hyphenate", False)}


def _css_target(name, opts):
    """Lector para el que se adapta el CSS, como en la ventana."""
    return design.target_for(PROFILES.get((name or "").lower(), ""), opts["epub2"], opts["kepub"])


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


def _default_chapters(book):
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    removed = convert.link_sections(book)
    for k in convert.duplicate_images(book):
        book.blocks[k].keep = False
    return chapters, removed


def _default_output(src, fmt, kepub=False, out_dir=None):
    src = Path(src)
    ext = OUT_EXTS[fmt] if not (fmt == "epub" and kepub) else ".kepub.epub"
    # misma extensión que el original (EPUB a EPUB, Word a Word): « (LNC)» para no pisarlo
    stem = src.stem + " (LNC)" if src.is_file() and src.suffix.lower() == "." + ext.rsplit(".", 1)[1] else src.stem
    return (Path(out_dir) if out_dir else src.parent) / (stem + ext)


def _same_file(a, b):
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def _convert_one(src, out=None, fmt="epub", profile=None, style="Clásico", lang="es", typography=True,
                 indent_all=False, pdf_size="A5"):
    opts = _profile(profile)
    if fmt == "kepub":
        opts["kepub"] = True
    elif fmt == "epub2":
        opts["epub2"] = True
    target = Path(out) if out else _default_output(src, fmt, kepub=opts["kepub"])
    if _same_file(target, src):
        raise convert.BookError(f"La salida «{target.name}» es el archivo original: elige otro nombre con -o.")
    book = convert.analyze(src)
    chapters, removed = _default_chapters(book)
    if fmt == "docx":
        convert.write_docx(book, chapters, target, removed=removed, typography=typography)
        return target, []
    if fmt in ("txt", "md"):
        convert.write_text(book, chapters, target, markdown=(fmt == "md"), removed=removed, typography=typography)
        return target, []
    if fmt == "pdf":
        notes = convert.write_pdf(book, chapters, target, pdf_size, removed=removed, lang=lang, typography=typography,
                                  style=style, gray=opts["gray"], shrink=opts["shrink"], indent_all=indent_all)
        return target, notes
    convert.write_epub(book, chapters, target, lang=lang, removed=removed, typography=typography, style=style,
                       shrink=opts["shrink"], gray=opts["gray"], epub2=opts["epub2"], kepub=opts["kepub"],
                       hyphenate=opts["hyphenate"], indent_all=indent_all, target=_css_target(profile, opts))
    return target, convert.check_epub(target)


def _cmd_convertir(args):
    target, problems = _convert_one(
        args.entrada, out=args.salida, fmt=args.formato, profile=args.perfil, style=args.estilo,
        lang=args.idioma, typography=not args.sin_tipografia, indent_all=args.sangria_todos,
        pdf_size=args.tamano_pdf,
    )
    print(f"OK: {target}")
    for p in problems:
        print(f"  AVISO: {p}")
    return 0


def _cmd_lote(args):
    folder = Path(args.carpeta)
    if not folder.is_dir():
        print(f"Error: «{folder}» no es una carpeta.", file=sys.stderr)
        return 1
    candidates = [f for f in sorted(folder.iterdir()) if f.is_file() and f.suffix.lower() in SOURCE_EXTS
                  and not f.stem.endswith(" (LNC)") and not f.name.lower().endswith(".kepub.epub")]
    stems = {}
    for f in candidates:
        stems.setdefault(f.stem.casefold(), set()).add(f.suffix.lower())
    # Un EPUB o un archivo del formato de salida junto a otro libro del mismo nombre es la salida de un lote anterior
    made = {".epub", "." + OUT_EXTS[args.formato].rsplit(".", 1)[1]}
    files = [f for f in candidates if not (f.suffix.lower() in made and len(stems[f.stem.casefold()]) > 1)]
    if not files:
        print("No se encontraron archivos compatibles en la carpeta.", file=sys.stderr)
        return 1
    errors = 0
    for f in files:
        try:
            out = _default_output(f, args.formato, kepub=(args.perfil == "kobo"), out_dir=args.salida)
            target, problems = _convert_one(f, out=out, fmt=args.formato, profile=args.perfil,
                                            style=args.estilo, lang=args.idioma, typography=not args.sin_tipografia,
                                            indent_all=args.sangria_todos)
            suffix = f" ({len(problems)} avisos)" if problems else ""
            print(f"OK: {f.name} -> {target.name}{suffix}")
        except Exception as e:
            errors += 1
            print(f"ERROR: {f.name}: {e}", file=sys.stderr)
    return 1 if errors else 0


def _cmd_calidad(args):
    book = convert.analyze(args.entrada)
    issues = convert.quality_report(book)
    if args.json:
        payload = {
            "titulo": book.title,
            "bloques": len(book.blocks),
            "capitulos": len(book.candidates),
            "avisos": [{"tipo": i.kind, "nivel": i.level, "pagina": i.page, "titulo": i.title,
                        "problema": i.problem, "solucion": i.solution} for i in issues],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"{book.title}: {len(book.candidates)} capítulos · {len(issues)} avisos")
        for i in issues:
            print(f"  [{i.level}] p.{i.page} · {i.title}: {i.problem}")
    return 0


def _cmd_omnibus(args):
    if any(_same_file(args.salida, src) for src in args.entradas):
        raise convert.BookError("La salida es uno de los tomos de entrada: elige otro nombre con -o.")
    parts = []
    for src in args.entradas:
        book = convert.analyze(src)
        chapters, removed = _default_chapters(book)
        parts.append((book, chapters, removed, []))
    first = parts[0][0]
    title = args.titulo or f"{first.title} (recopilatorio)"
    book, chapters, removed, breaks = convert.combine(parts, title)
    opts = _profile(args.perfil)
    convert.write_epub(book, chapters, args.salida, lang=args.idioma, removed=removed, breaks=breaks,
                       typography=not args.sin_tipografia, style=args.estilo, shrink=opts["shrink"],
                       gray=opts["gray"], epub2=opts["epub2"], kepub=opts["kepub"], hyphenate=opts["hyphenate"],
                       target=_css_target(args.perfil, opts))
    problems = convert.check_epub(args.salida)
    print(f"OK: {args.salida}")
    for p in problems:
        print(f"  AVISO: {p}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="LightScriptor", description="Conversor editorial de novelas ligeras (CLI).",
        # el .exe es de ventana: cmd no espera a que acabe y su indicador se mezcla con la salida
        epilog="Con LightScriptor.exe, en cmd: start /wait LightScriptor.exe convertir libro.pdf; "
               "en PowerShell: Start-Process -Wait -NoNewWindow LightScriptor.exe 'convertir','libro.pdf'.")
    parser.add_argument("--version", action="store_true", help="Muestra la versión instalada.")
    sub = parser.add_subparsers(dest="cmd")

    def add_common(p):
        p.add_argument("--formato", choices=("epub", "kepub", "epub2", "pdf", "docx", "md", "txt"), default="epub")
        p.add_argument("--perfil", choices=tuple(PROFILES), default=None)
        p.add_argument("--estilo", default="Clásico")
        p.add_argument("--idioma", default="es")
        p.add_argument("--sin-tipografia", action="store_true")
        p.add_argument("--sangria-todos", action="store_true")

    p_conv = sub.add_parser("convertir", help="Convierte un libro a EPUB, PDF, Word, Markdown o TXT.")
    p_conv.add_argument("entrada", help="Archivo PDF, EPUB, DOCX, TXT, MD, HTML o carpeta de capítulos.")
    p_conv.add_argument("-o", "--salida", default=None, help="Ruta del archivo de salida.")
    p_conv.add_argument("--tamano-pdf", default="A5", choices=list(convert.PDF_SIZES),
                        help="Tamaño de página para salida PDF.")
    add_common(p_conv)

    p_lote = sub.add_parser("lote", help="Convierte todos los libros compatibles de una carpeta.")
    p_lote.add_argument("carpeta", help="Carpeta de origen.")
    p_lote.add_argument("-o", "--salida", default=None, help="Carpeta de destino.")
    add_common(p_lote)

    p_cal = sub.add_parser("calidad", help="Ejecuta el informe de calidad sin abrir la ventana.")
    p_cal.add_argument("entrada", help="Libro a analizar.")
    p_cal.add_argument("--json", action="store_true", help="Devuelve el resultado en formato JSON.")

    p_omn = sub.add_parser("omnibus", help="Une varios tomos en un único EPUB recopilatorio.")
    p_omn.add_argument("entradas", nargs="+", help="Libros de entrada en orden.")
    p_omn.add_argument("-o", "--salida", required=True, help="Archivo EPUB de salida.")
    p_omn.add_argument("--titulo", default="", help="Título del recopilatorio.")
    add_common(p_omn)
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
    try:
        if args.cmd == "convertir":
            return _cmd_convertir(args)
        if args.cmd == "lote":
            return _cmd_lote(args)
        if args.cmd == "calidad":
            return _cmd_calidad(args)
        if args.cmd == "omnibus":
            return _cmd_omnibus(args)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    parser.print_help()
    return 0
