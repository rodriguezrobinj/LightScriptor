"""Comprueba dos PDF de 1884 sin descargar archivos ni usar la capa de texto del PDF.

    python -m benchmarks.illustrated_scans campana.pdf roble.pdf

Los enlaces y el criterio de revisión están en docs/revision-escaneos-y-distribucion.md.
"""
import argparse
import hashlib
from pathlib import Path

import pymupdf

from lnc.motor import ocr
from lnc.motor.ocr.layout import PICTURE


# Página del PDF (desde 1) y altura interior del dibujo, en porcentaje, a mitad del ancho.
BOOKS = (
    ("a5799d6bd74cb809f8ffd5ddde3d50fdbc5178f7deeca15669e9faaa21ed0327",
     {11: 25, 16: 68, 17: 71, 19: 42, 23: 32, 35: 42, 47: 28, 57: 65, 62: 38, 65: 29, 68: 54, 71: 27, 77: 28, 81: 27, 87: 33}),
    ("bfe57128b870f4a6dd74b5c31bd3b3189d19bfdb4180acc635a1d01426f6baf6",
     {11: 35, 17: 55, 21: 55, 22: 68, 23: 29, 33: 43, 37: 68, 43: 65, 60: 63, 70: 66, 75: 29, 81: 63, 83: 29, 87: 39}),
)
CONTROLS = (12, 27, 44, 67, 13, 15, 18, 24, 29, 32, 40, 49, 58, 73)


def check(path, digest, drawings):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError(f"{path} no es la edición prevista. Comprueba el archivo y el orden de los dos libros.")
    bad = 0
    with pymupdf.open(path) as doc:
        for number in sorted([*drawings, *CONTROLS]):
            page = doc[number - 1]
            result = ocr.read_page(page, ocr.clean_settings({}))
            boxes = [pymupdf.Rect(r["box"]) for r in result["regions"] if r["kind"] == PICTURE]
            if number in drawings:
                point = pymupdf.Point(page.rect.width / 2, page.rect.height * drawings[number] / 100)
                ok = len(boxes) == 1 and point in boxes[0]
            else:
                ok = not boxes
            text = ocr.text_of(result)
            ok = ok and bool(text.strip())
            bad += not ok
            print("ok" if ok else "REVISAR", path.name, number, len(text), "caracteres", boxes, flush=True)
    return bad


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campana", type=Path)
    parser.add_argument("roble", type=Path)
    args = parser.parse_args()
    failed = sum(check(path, *book) for path, book in zip((args.campana, args.roble), BOOKS))
    print(f"{failed} páginas para revisar")
    raise SystemExit(bool(failed))
