"""Catálogo de los libros de este equipo que sirven de muestra: qué tiene cada uno, para saber qué queda sin probar.

    python -m benchmarks.catalog "<carpeta>;<otra>" [--out informe.json]

Solo lee. El informe se queda en benchmarks/reports/, que no se versiona: los libros son de quien los tiene."""
import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

from benchmarks.evaluation import reading

KINDS = (".pdf", ".epub", ".docx")


def books(folders):
    """Los libros de unas carpetas separadas por «;», del más pequeño al más grande."""
    found = [p for folder in folders.split(";") if folder.strip() for p in Path(folder.strip()).rglob("*") if p.suffix.lower() in KINDS]
    return sorted((p for p in found if not p.name.startswith("~$")), key=lambda p: (p.stat().st_size, p.name))


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:10]


def words(got):
    return Counter(re.findall(r"\w+", (" ".join(got.paragraphs) + " " + got.notes).casefold()))


def language(text):
    count = lambda pattern: len(re.findall(pattern, text))
    if count("[가-힣]") > len(text) * 0.2:
        return "ko"
    if count("[぀-ヿ]") > len(text) * 0.1:
        return "ja"
    if count("[一-鿿]") > len(text) * 0.2:
        return "zh"
    return "en" if count(r"(?i)\b(the|and|of)\b") > count(r"(?i)\b(el|la|que|de)\b") else "es"


def _pdf(path):
    with pymupdf.open(path) as doc:
        step = max(1, len(doc) // 12)
        sample = [doc[n] for n in range(0, len(doc), step)]
        text = " ".join(p.get_text() for p in sample)
        lines = [[b for b in p.get_text("blocks") if b[6] == 0 and len(b[4]) > 80] for p in sample]
        photos = sum(any(i["bbox"][2] - i["bbox"][0] > p.rect.width * 0.9 and i["bbox"][3] - i["bbox"][1] > p.rect.height * 0.9 for i in p.get_image_info()) and len(p.get_text().split()) < 5
                     for p in sample)
        return {"páginas": len(doc), "escaneado": photos > len(sample) * 0.6, "idioma": language(text), "índice": bool(doc.get_toc()),
                "ilustraciones": sum(bool(p.get_images()) for p in sample) > 0, "fuentes": len({f[3] for p in sample for f in p.get_fonts()}),
                "columnas": sum(any(a[2] < b[0] and min(a[3], b[3]) - max(a[1], b[1]) > 40 for a in found for b in found) for found in lines) > len(sample) / 3}


def _zip(path):
    import zipfile
    got = reading.READ[path.suffix[1:].lower()](path)
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        text = b"".join(z.read(n) for n in names if n.endswith((".xhtml", ".html", ".htm", ".opf", "document.xml"))).decode("utf-8", "replace")
    version = re.search(r'<package\b[^>]*version="(\d)', text)
    return {"versión": version[1] if version else "", "idioma": language(" ".join(got.paragraphs)), "palabras": words(got).total(), "títulos": len(got.headings), "ilustraciones": len(got.images),
            "tablas": bool(re.search(r"<(table|w:tbl)\b", text)), "notas": bool(got.notes or re.search(r'noteref|class="nota', text)), "capitular": bool(re.search(r"dropCap|drop-?cap|first-letter", text)),
            "fuentes": sum(n.lower().endswith((".ttf", ".otf", ".woff", ".woff2", ".odttf")) for n in names)}


def describe(path):
    row = {"archivo": path.name, "huella": digest(path), "formato": path.suffix[1:].lower(), "MB": round(path.stat().st_size / 1e6, 1)}
    try:
        return row | (_pdf(path) if row["formato"] == "pdf" else _zip(path))
    except Exception as e:  # un archivo roto también se cataloga
        return row | {"no se pudo leer": f"{type(e).__name__}: {e}"[:200]}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m benchmarks.catalog", description="Qué tiene cada libro de unas carpetas.")
    parser.add_argument("folders")
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "reports" / "catalogo.json")
    args = parser.parse_args(argv)
    rows = []
    for path in books(args.folders):
        rows.append(describe(path))
        print(" · ".join(f"{k}: {v}" for k, v in rows[-1].items() if k not in ("huella", "archivo") and v not in ("", False)), "·", path.name[:50], flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(rows)} libros. Catálogo: {args.out}")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
