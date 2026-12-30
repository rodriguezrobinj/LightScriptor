"""Inspección de las dos ediciones, sin guardar copias de sus páginas."""
import pymupdf
from PIL import Image, ImageOps
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QListWidget, QComboBox,
                               QFileDialog, QPlainTextEdit)
from lnc.motor import fidelity


def choose(app, result=None):
    original = str(app.pdf) if result and app.pdf and str(app.pdf).lower().endswith(".pdf") else ""
    original = original or QFileDialog.getOpenFileName(app.root, "PDF original", "", "PDF (*.pdf)")[0]
    if not original:
        return
    result = result or QFileDialog.getOpenFileName(app.root, "PDF resultante", "", "PDF (*.pdf)")[0]
    if result:
        app.run(fidelity.audit, (original, str(result)), lambda data: display(app.root, original, result, data),
                report=True, busy="Comparando páginas…")


def display(parent, original, result, data):
    pages, detail = data
    win = QDialog(parent)
    from pathlib import Path
    win.setWindowTitle(f"Fidelidad de PDF · {Path(original).name} → {Path(result).name}")
    win.resize(850, 680)
    layout = QVBoxLayout(win)
    summary = QLabel(f"Coincidencia media de tinta  {sum(p.score for p in pages)/len(pages):.1f} %\n"
                     "Se comparan páginas del mismo número. La repaginación y el OCR pueden producir diferencias.\n"
                     + detail)
    summary.setTextFormat(Qt.PlainText)
    summary.setWordWrap(True)
    layout.addWidget(summary)
    row = QHBoxLayout()
    layout.addLayout(row, 1)
    listing = QListWidget()
    listing.setMaximumWidth(175)
    row.addWidget(listing)
    ordered = sorted(pages, key=lambda p: p.score)
    listing.addItems([f"Pág. {p.number} · {p.score:g} %" for p in ordered])
    right = QVBoxLayout()
    row.addLayout(right, 1)
    mode = QComboBox()
    mode.addItems(["Diferencias en rojo", "Superposición", "Original", "Resultado"])
    right.addWidget(mode)
    preview = QLabel(alignment=Qt.AlignCenter)
    preview.setMinimumSize(1, 1)
    right.addWidget(preview, 1)
    info = QPlainTextEdit(readOnly=True)
    info.setMaximumHeight(92)
    right.addWidget(info)

    def show():
        page = ordered[listing.currentRow()]
        try:
            images = []
            for path in (original, result):
                with pymupdf.open(path) as doc:
                    images.append(fidelity.raster(doc[page.number - 1], 950) if page.number <= len(doc)
                                  else Image.new("RGB", (950, 950), "white"))
            a, b = images
            view = mode.currentIndex()
            pic = (ImageOps.colorize(fidelity.difference(a, b), "white", "red") if view == 0 else
                   Image.blend(a, b, .5) if view == 1 else images[view - 2])
            buf = pic.tobytes()
            pix = QPixmap.fromImage(QImage(buf, pic.width, pic.height, pic.width * 3, QImage.Format_RGB888))
            preview.setPixmap(pix.scaled(preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            info.setPlainText(page.note or "Misma hoja, fuentes, márgenes y posiciones de imágenes.")
        except (OSError, RuntimeError, ValueError) as e:
            preview.clear()
            info.setPlainText(str(e))

    listing.currentRowChanged.connect(show)
    mode.currentIndexChanged.connect(show)
    win.show()
    listing.setCurrentRow(0)
    win.exec()
    win.deleteLater()
