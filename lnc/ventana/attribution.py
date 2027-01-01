"""Créditos junto a los resultados. El proveedor es el de la traducción, aunque ya se haya elegido otro."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel

from lnc import ROOT

BADGE = str(ROOT / "licencias" / "google-translate.png")
GOOGLE = "Google Cloud (clave)"


class Credit(QLabel):
    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.hide()

    def display(self, engines):
        self.clear()
        self.setStyleSheet("")
        self.setAccessibleName("")
        if GOOGLE in engines:
            self.setPixmap(QPixmap(BADGE))
            self.setStyleSheet("background:white; padding:4px")
            self.setAccessibleName("Traducción automática de Google Translate")
        elif "DeepL" in engines:
            self.setText("DeepL · DeepL.com")
        elif "Google (gratis, sin clave)" in engines:
            self.setText("Google Translate (vía no oficial)")
        self.setVisible(bool(self.text() or self.accessibleName()))
