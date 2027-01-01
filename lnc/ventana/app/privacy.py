"""Antes de enviar algo a un destino nuevo se pregunta, con lo que dice lnc/motor/privacy.py, y Ayuda → «Qué sale del equipo» lo enseña
todo. Permitir un destino no permite otro: cambiar de motor vuelve a preguntar."""
import html

from PySide6.QtWidgets import QComboBox, QTextBrowser

from lnc.motor import privacy, translate
from lnc.motor.translate import conditions
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox

ASK = "Es la primera vez que LightScriptor envía esto a ese destino."


class PrivacyMixin:
    def allowed(self, flow):
        """¿Se puede enviar sin preguntar? Lo que no sale del equipo, y lo ya permitido."""
        return privacy.allowed(flow, self.settings.get("sends"))

    def allow(self, flow):
        """Recuerda que la persona permitió ese envío."""
        if not self.allowed(flow):
            kept = self.settings.get("sends")
            self.settings["sends"] = [*(kept if isinstance(kept, list) else ()), flow.key]
            self.save_settings()

    def may_send(self, flow, parent=None):
        """Pregunta si ese destino es nuevo. False: no se envía nada."""
        if self.allowed(flow):
            return True
        if not messagebox.askyesno(flow.name, f"{ASK}\n\n{flow.notice}\n\n¿Enviar?", parent=parent, careful=True):
            return False
        self.allow(flow)
        return True

    def show_engine_terms(self):
        """Fichas sin conexión. Solo se abre una web al pulsar su enlace."""
        if self.raise_tool("engine_terms_window"):
            return
        win, column = self.dialog("Motores de traducción y condiciones de uso")
        win.resize(*theme.DIALOG["m"])
        engine, page = QComboBox(), QTextBrowser()
        engine.setAccessibleName("Motor de traducción")
        engine.addItems(list(translate.ENGINES))
        prefs = self.settings.get("translate")
        if isinstance(prefs, dict) and prefs.get("engine") in translate.ENGINES:
            engine.setCurrentText(prefs["engine"])
        page.setAccessibleName("Condiciones del motor")
        page.setOpenExternalLinks(True)

        def show(name):
            card = conditions.ENGINES.get(name, conditions.UNKNOWN)
            fields = (("Licencia, edad y uso comercial", card.use), ("Conservación y entrenamiento", card.data),
                      ("Coste y cuotas", card.cost), ("Créditos al publicar", card.credit))
            links = " · ".join(f'<a href="{html.escape(url)}">{title}</a>' for title, url in card.sources)
            page.setHtml(f"<h3>{html.escape(name)}</h3><p><b>{card.warning}</b></p>"
                         + "".join(f"<p><b>{title}</b><br>{html.escape(text)}</p>" for title, text in fields)
                         + f"<p>{links}</p><hr><p>{conditions.RIGHTS}</p><p>Resumen orientativo del {conditions.REVIEWED}. "
                         "Comprueba las condiciones vigentes de tu región antes de enviar o publicar.</p>")

        engine.currentTextChanged.connect(show)
        show(engine.currentText())
        column.addWidget(engine)
        column.addWidget(page, 1)
        column.addLayout(qtk.row(1, qtk.button("Cerrar", win.close)))
        self.engine_terms_window = win
        win.show()

    def show_privacy(self):
        """Ayuda → «Qué sale del equipo…»: cada función que envía algo, con lo que está elegido ahora."""
        if self.raise_tool("privacy_window"):
            return
        win, column = self.dialog("Qué sale del equipo")
        win.resize(*theme.DIALOG["m"])
        prefs = self.settings.get("translate")
        rows = []
        for flow in privacy.every(prefs if isinstance(prefs, dict) else {}, self.grammar_engine()[:2]):
            facts = [("Qué se envía", flow.data), ("A dónde", flow.to), ("Coste", flow.cost), ("Qué se guarda", flow.kept)]
            rows.append(f"<h3>{html.escape(flow.name)}</h3><p><b>{html.escape(flow.reach)}.</b></p><p>"
                        + "<br>".join(f"{name}: {html.escape(text)}" for name, text in facts)
                        + (f"<br>{html.escape(flow.warning)}" if flow.warning else "")
                        + (f'<br><a href="{html.escape(flow.link)}">Su política de datos</a>' if flow.link else "") + "</p>")
        page = QTextBrowser()
        page.setOpenExternalLinks(True)
        page.setAccessibleName("Qué sale del equipo, por función")
        page.setHtml("<p>Convertir, corregir, maquetar y exportar no envía nada. Esto es lo que hacen las demás funciones con lo que tienes "
                     "elegido ahora en Opciones.</p>" + "".join(rows))
        column.addWidget(page, 1)
        again = qtk.button("Volver a preguntar antes de enviar", lambda: forget())
        again.setToolTip("Olvida los destinos que ya permitiste")
        again.setEnabled(bool(self.settings.get("sends")))

        def forget():
            self.settings.pop("sends", None)
            self.save_settings()
            again.setEnabled(False)
        column.addLayout(qtk.row(again, 1, qtk.button("Cerrar", win.close)))
        self.privacy_window = win
        win.show()
