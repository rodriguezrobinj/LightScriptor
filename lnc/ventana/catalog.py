"""«Compartir biblioteca (OPDS)…»: qué ediciones se ven, quién puede entrar, y la dirección para el lector."""
import io
import secrets
from pathlib import Path

import segno
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit

from lnc.motor.series.files import output_path, saved_output
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion import opds
from lnc.util import credentials
from lnc.util.system import disk_reason

TITLE = "Compartir biblioteca (OPDS)"
SERVER = None  # el que está encendido: sigue con la ventana cerrada, hasta apagarlo o salir


def stop():
    global SERVER
    if SERVER:
        SERVER.shutdown()
        SERVER.server_close()
        SERVER = None


def show(app):
    if app.raise_tool("catalog_window"):
        return app.catalog_window
    data = opds.load()
    win, column = app.dialog(TITLE)
    win.resize(*theme.DIALOG["m"])
    about = qtk.label("Los lectores compatibles (KOReader, Thorium, Moon+ Reader…) ven y bajan solo lo de esta lista. Nunca las revisiones ni "
                      "los proyectos.", "muted")
    about.setWordWrap(True)
    column.addWidget(about)
    table = qtk.RowList(("title", "series", "kind"), {"title": "Edición", "series": "Serie", "kind": "Formato"}, {"series": 190, "kind": 90})
    table.setAccessibleName("Ediciones que se comparten")
    column.addWidget(table, 1)
    who = QComboBox()
    who.setAccessibleName("Quién puede entrar")
    who.addItems(["Solo este equipo", "Red local, con contraseña"])
    who.setCurrentIndex(int(data["lan"]))
    user, password = QLineEdit(data["user"]), QLineEdit(credentials.get("opds") or secrets.token_urlsafe(9))
    user.setAccessibleName("Usuario")
    password.setAccessibleName("Contraseña")
    access = [qtk.label("Usuario"), user, qtk.label("Contraseña"), password]
    column.addLayout(qtk.row(qtk.label("Quién entra"), who, *access, 1))
    warning = qtk.label("En la red local, la contraseña y los libros viajan sin cifrar: úsalo solo en una red de confianza. Si Windows pregunta "
                        "en el Firewall, permite solo redes privadas.", "muted")
    warning.setWordWrap(True)
    column.addWidget(warning)
    qr = QLabel()
    qr.setAccessibleName("Código QR de la dirección")
    address = qtk.label("", "title")
    address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
    copy = qtk.button("Copiar dirección", lambda: QApplication.clipboard().setText(address.text()))
    column.addLayout(qtk.row(qr, address, copy, 1))

    def keep():
        data.update(lan=who.currentIndex() == 1, user=user.text().strip() or "lector")
        try:
            opds.save(data)
        except OSError as e:
            messagebox.showerror(TITLE, f"No se pudo guardar la lista: {disk_reason(e)}", parent=win)

    def fill():
        table.delete(*table.get_children())
        found = {str(b["path"]): b for b in opds.Catalog(data["files"]).books()}
        for path in data["files"]:
            book = found.get(str(Path(path)))
            series = " · ".join(filter(None, [book["series"], book["volume"]])) if book else ""
            table.insert("", "end", path, (book["title"] if book else f"{Path(path).name} (no se encuentra)", series,
                                           Path(path).suffix[1:].upper()))
            table.tip(path, "title", path)
        if SERVER:
            SERVER.catalog.files = list(data["files"])
        renew()

    def renew():
        lan = who.currentIndex() == 1
        for part in (*access, warning):
            part.setVisible(lan)
        for part in (who, user, password):
            part.setEnabled(not SERVER)
        host = SERVER.server_address[0] if SERVER else ""
        address.setText(f"http://{host}:{SERVER.port}/opds" if SERVER else "Apagado")
        copy.setVisible(bool(SERVER))
        switch.setText("Apagar" if SERVER else "Encender")
        switch.setEnabled(bool(SERVER or data["files"]))
        switch.setToolTip("" if SERVER or data["files"] else "Añade antes algún libro.")
        drop.setEnabled(bool(table.selection()))
        qr.setVisible(bool(SERVER) and host != "127.0.0.1")
        if qr.isVisibleTo(win):
            png, picture = io.BytesIO(), QPixmap()
            segno.make(address.text()).save(png, kind="png", scale=4, border=4)
            picture.loadFromData(png.getvalue(), "PNG")
            qr.setPixmap(picture)

    def add(paths):
        have = set(data["files"])
        new = [str(Path(p).resolve()) for p in paths if opds.can_share(p)]
        data["files"] += [p for p in dict.fromkeys(new) if p not in have]
        keep()
        fill()

    def add_files():
        kinds = " ".join(f"*{k}" for k in opds.KINDS)
        add(filedialog.askopenfilenames(parent=win, title="Añadir ediciones", filetypes=[("Libros", kinds)]) or ())

    def add_library():
        ready = [output_path(p, saved_output(p)) for p in app.settings.get("recent", []) if isinstance(p, str)]
        ready = [p for p in ready if p and Path(p).is_file() and p not in data["files"]]
        if not ready:
            messagebox.showinfo(TITLE, "No hay más EPUB generados entre los libros recientes.", parent=win)
        elif messagebox.askyesno(TITLE, "Se añadirán:\n\n" + "\n".join(f"· {Path(p).name}" for p in ready[:12]) + (
                f"\n· y {len(ready) - 12} más" if len(ready) > 12 else ""), parent=win):
            add(ready)

    def remove():
        gone = set(table.selection())
        data["files"] = [p for p in data["files"] if p not in gone]
        keep()
        fill()

    def toggle():
        global SERVER
        if SERVER:
            stop()
            renew()
            return
        lan, host = who.currentIndex() == 1, "127.0.0.1"
        if lan:
            host = opds.lan_ip()
            if host.startswith("127."):
                messagebox.showerror(TITLE, "No hay red local: conecta el equipo a la Wi-Fi.", parent=win)
                return
        keep()
        for port in (opds.PORT, 0):  # 0: cualquiera libre, si el de siempre está ocupado
            try:
                if lan:
                    credentials.put("opds", data["user"], password.text())
                SERVER = opds.start(data["files"], host, port, data["user"], password.text() if lan else "")
                break
            except (OSError, ValueError) as e:
                if port and isinstance(e, OSError):
                    continue
                messagebox.showerror(TITLE, f"No se pudo encender: {disk_reason(e)}", parent=win)
                break
        renew()

    more, library, drop = qtk.button("Añadir archivos…", add_files), qtk.button("Añadir los generados…", add_library), qtk.button("Quitar", remove)
    switch = qtk.button("Encender", toggle, "primary")
    column.addLayout(qtk.row(more, library, drop, 1, qtk.button("Cerrar", win.close), switch))
    table.selected.connect(lambda: drop.setEnabled(bool(table.selection())))
    table.bind_key(Qt.Key.Key_Delete, lambda *_: table.selection() and remove())
    who.currentIndexChanged.connect(lambda _: (keep(), renew()))
    fill()
    app.catalog_window = win
    win.parts = {"add": add, "toggle": toggle, "who": who, "table": table, "address": address, "password": password}
    win.show()
    return win
