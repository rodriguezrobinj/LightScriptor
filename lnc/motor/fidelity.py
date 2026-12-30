"""Comparación por número de página. La tinta excluye el blanco común a ambas hojas."""
from collections import Counter
from dataclasses import dataclass
import re
import unicodedata

import pymupdf
from PIL import Image, ImageChops, ImageOps


@dataclass
class Page:
    number: int
    score: float
    note: str


def raster(page, width=384):
    rect = page.rect
    scale = width / max(rect.width, rect.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB)
    image = Image.new("RGB", (width, width), "white")
    image.paste(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
    return image


def difference(a, b):
    return ImageChops.difference(a, b).convert("L")


def similarity(a, b):
    ink = ImageOps.invert(ImageChops.darker(a, b).convert("L"))
    def mass(image):
        return sum(i * n for i, n in enumerate(image.histogram()))
    return round(100 * (1 - mass(difference(a, b)) / max(1, mass(ink))), 2)


def words(page):
    return Counter(re.findall(r"\w+", unicodedata.normalize("NFKC", page.get_text()).casefold()))


def describe(page):
    spans = [s for b in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
             for line in b.get("lines", []) for s in line["spans"] if s["text"].strip()]
    fonts = sorted({s["font"].split("+")[-1] for s in spans})
    margins = ""
    if spans:
        boxes = [pymupdf.Rect(s["bbox"]) * page.rotation_matrix for s in spans]
        margins = ", ".join(str(round(v)) for v in (min(b.x0 for b in boxes), min(b.y0 for b in boxes),
                            page.rect.width - max(b.x1 for b in boxes), page.rect.height - max(b.y1 for b in boxes)))
    return (f"{page.rect.width:.1f} × {page.rect.height:.1f} pt", ", ".join(fonts) or "Sin texto",
            margins or "—", [(round(r[0]), round(r[1])) for i in page.get_image_info() for r in [i["bbox"]]])


def audit(original, result, progress=None):
    pages, left, right = [], Counter(), Counter()
    with pymupdf.open(original) as a, pymupdf.open(result) as b:
        if not a.is_pdf or not b.is_pdf or a.needs_pass or b.needs_pass or not len(a) or not len(b):
            raise ValueError("Elige dos PDF con páginas y sin contraseña.")
        total = max(len(a), len(b))
        for i in range(total):
            x, y = a[i] if i < len(a) else None, b[i] if i < len(b) else None
            if x is not None:
                left.update(words(x))
            if y is not None:
                right.update(words(y))
            if x is None or y is None:
                pages.append(Page(i + 1, 0, "Página adicional" if x is None else "Falta la página"))
            else:
                notes = []
                for label, old, new in zip(("Hoja", "Fuentes", "Márgenes de texto (izq., sup., der., inf.) en pt",
                                            "Imágenes (posición en pt)"), describe(x), describe(y)):
                    if old != new:
                        notes.append(f"{label}  {str(old)[:180]} → {str(new)[:180]}")
                pages.append(Page(i + 1, similarity(raster(x), raster(y)), "\n".join(notes)))
            if progress:
                progress(i + 1, total)
    missing = left - right
    detail = ("Sin texto extraíble en uno o ambos PDF" if not left or not right else
              f"Palabras con menos apariciones en el resultado ({missing.total()} en total)  "
              + ", ".join(f"{w} ×{n}" for w, n in missing.most_common(12)))
    return pages, detail
