"""Valoración local de cuatro traducciones anónimas de los mismos fragmentos."""
import json
import random
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QLabel, QMessageBox, QPushButton,
                               QSpinBox, QTextBrowser, QVBoxLayout)

from lnc.motor.translate import PROFILES

TITLE = "Comparar perfiles a ciegas"
RUBRIC = (("Fidelidad", 25), ("Naturalidad", 20), ("Coherencia", 15), ("Voz de los personajes", 15),
          ("Terminología", 10), ("Tono literario", 10), ("Puntuación y formato", 5))


def compare_profiles(parent):
    path, _ = QFileDialog.getOpenFileName(parent, "Abrir muestra de cuatro perfiles", "", "Muestras (*.json)")
    if not path:
        return
    try:
        data = json.loads(Path(path).read_text("utf-8-sig"))
        source, profiles = data["original"], data["profiles"]
        if not isinstance(profiles, dict) or set(profiles) != set(PROFILES):
            raise ValueError
        if not all(isinstance(lines, list) and lines and len(lines) == len(source)
                   and all(isinstance(v, str) and v.strip() for v in lines) for lines in [source, *profiles.values()]):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        QMessageBox.warning(parent, TITLE, "La muestra debe contener el original y cuatro versiones con los mismos fragmentos.")
        return

    win = QDialog(parent)
    win.setObjectName("blindProfiles")
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.setWindowTitle(TITLE)
    win.resize(780, 680)
    layout = QVBoxLayout(win)
    title = QLabel()
    layout.addWidget(title)
    page = QTextBrowser()
    layout.addWidget(page, 1)
    form = QFormLayout()
    layout.addLayout(form)
    boxes = []
    severe = QCheckBox("Hay un error grave de sentido")
    button = QPushButton("Siguiente versión")
    button.setObjectName("nextRating")

    def check():
        button.setEnabled(all(box.value() for box in boxes))

    for label, weight in RUBRIC:
        box = QSpinBox()
        box.setRange(0, 5)
        box.setSpecialValueText("Sin valorar")
        box.setAccessibleName(label)
        box.valueChanged.connect(check)
        boxes.append(box)
        form.addRow(f"{label} ({weight} %)", box)
    layout.addWidget(severe)
    layout.addWidget(button)
    order = list(PROFILES)
    random.SystemRandom().shuffle(order)
    scores = []

    def advance(record=True):
        if record:
            values = [box.value() for box in boxes]
            total = sum(v * weight for v, (_, weight) in zip(values, RUBRIC)) / 100
            scores.append((total, severe.isChecked(), values))
        n = len(scores)
        if n == len(order):
            title.setText("Resultados sobre 5 · Selecciona el informe para copiarlo antes de cerrar.")
            rows = [" · ".join(label for label, _ in RUBRIC)]
            for i, (score, error, values) in enumerate(scores):
                value = f"{score:.2f}".replace(".", ",")
                rows.append(f"{'ABCD'[i]} — {PROFILES[order[i]].title}   {value}" + (" · Error grave" if error else "")
                            + "\n" + " · ".join(map(str, values)))
            page.setPlainText("\n\n".join(rows))
            for box in boxes:
                form.setRowVisible(box, False)
            severe.hide()
            button.hide()
            return
        title.setText(f"Versión {'ABCD'[n]} de cuatro · Puntúa la muestra de 1 (muy mal) a 5 (excelente).")
        context = data.get("context") or ""
        pairs = [f"{a}\n{b}" for a, b in zip(source, profiles[order[n]])]
        page.setPlainText("\n\n".join(filter(None, [str(context), *pairs])))
        for box in boxes:
            box.setValue(0)
        severe.setChecked(False)
        if n == len(order) - 1:
            button.setText("Revelar perfiles y resultados")
        check()

    button.clicked.connect(lambda: advance())
    advance(False)
    win.open()
