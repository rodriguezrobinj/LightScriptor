"""Recorrido inicial: unos pasos cortos que señalan cada parte de la ventana. Se puede omitir y repetir desde Ayuda."""

import shiboken6
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QWidget

from lnc.qt import qtk, theme
from lnc.ventana import assistant
from lnc.ventana.workspaces import FULL, SIMPLE

# (título, texto, de qué parte de la ventana habla). La parte puede no verse (sin libro abierto): entonces no se señala
STEPS = [
    ("Convierte tu primer libro", "Abre un PDF, un EPUB o un Word, o suéltalo sobre la ventana. El original no se cambia: "
     "tus correcciones se guardan en un archivo aparte, junto a él.", lambda app: app.home_content),
    ("Revisa los capítulos", "A la izquierda sale la lista de capítulos, ilustraciones y separadores. Un clic en «Tipo» "
     "cambia lo que es cada fila. A la derecha ves el original y cómo quedará.", lambda app: app.left_pane),
    ("Corrige el texto", "«Editar texto…» abre el libro como en un procesador de textos. «Herramientas» tiene la "
     "ortografía, el informe de calidad, las ilustraciones y la traducción.", lambda app: app.tools_btn),
    ("Elige un espacio de trabajo", "«Espacio» prepara la ventana para cada tarea: traducir, corregir, maquetar, leer o "
     "publicar. Cada uno recuerda cómo lo dejaste.", lambda app: app.desk_btn),
    ("Trabaja con varios libros", "Ctrl+T abre otra pestaña. Cada libro lleva su deshacer y sus tareas, que siguen aunque "
     "pases a otro.", lambda app: None),
    ("Genera el EPUB", "«Generar EPUB…» lo crea y lo comprueba. En «Herramientas» → «Exportar como» están Word, PDF y otros "
     "formatos.", lambda app: app.gen_btn),
]


class _Frame(QWidget):
    """Marco alrededor de la parte de la que se habla. No recibe clics."""

    def __init__(self, parent, color):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.color = color

    def around(self, widget):
        top = self.parentWidget()
        self.setGeometry(QRect(widget.mapTo(top, QPoint(0, 0)), widget.size()).adjusted(-3, -3, 3, 3) & top.rect())
        self.raise_()
        self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(self.color), 3))
        painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 6, 6)


def show(app):
    """Abre el recorrido. Al acabar u omitirlo queda apuntado: no vuelve a salir solo."""
    if app.raise_tool("tour_window"):
        return app.tour_window
    win, column = app.dialog("Recorrido inicial")
    win.dock_action = None
    app.tour_window = win
    top = app.root.window()
    frame = _Frame(top, theme.colors(app.dark)["acc"])
    title, text, count = qtk.label("", "title"), qtk.label(), qtk.label("", "muted")
    text.setWordWrap(True)
    text.setMinimumWidth(440)
    text.setMinimumHeight(70)
    text.setAlignment(Qt.AlignmentFlag.AlignTop)
    basic = QCheckBox("Modo sencillo: solo lo necesario a la vista (se cambia en «Espacio»)")
    basic.setChecked(app.desk.simple)
    basic.toggled.connect(lambda on: app.desk.set_level(SIMPLE if on else FULL))
    guide = qtk.button("Empezar con el asistente…", lambda: (win.close(), assistant.show(app)))
    guide.setToolTip("Abre un libro, dice qué trae y qué revisar, y prepara la salida")
    back = qtk.button("Atrás", lambda: go(-1))
    forward = qtk.button("Siguiente", lambda: go(1), "primary")
    at = [0]

    def go(delta):
        at[0] += delta
        if at[0] >= len(STEPS):
            win.close()
            return
        name, said, part = STEPS[at[0]]
        title.setText(name)
        text.setText(said)
        count.setText(f"{at[0] + 1} de {len(STEPS)}")
        basic.setVisible(at[0] == 2)
        guide.setVisible(at[0] == 0)
        back.setEnabled(at[0] > 0)
        forward.setText("Terminar" if at[0] == len(STEPS) - 1 else "Siguiente")
        widget = part(app)
        if widget is not None and widget.isVisible():
            frame.around(widget)
        else:
            frame.hide()

    def leave():
        if shiboken6.isValid(frame):
            frame.hide()
            frame.deleteLater()
        app.settings["tour_done"] = True
        app.save_settings()
        win.on_reject = None
        win.close()
    win.on_reject = leave
    column.addWidget(title)
    column.addWidget(text, 1)
    column.addWidget(basic)
    column.addWidget(guide, 0, Qt.AlignmentFlag.AlignLeft)
    column.addLayout(qtk.row(count, 1, qtk.button("Omitir", win.close), back, forward))
    win.parts = {"title": title, "next": lambda: go(1), "back": lambda: go(-1), "basic": basic, "frame": frame}
    go(0)
    win.show()
    return win


def first_time(app):
    """La primera vez que se abre la aplicación: nadie la ha usado aún en este equipo."""
    if not app.settings.get("tour_done") and not app.settings.get("recent") and not app.book and not app.done:
        show(app)
