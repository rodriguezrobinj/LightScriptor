"""Presenta la salida y ofrece formas de enviar el EPUB a otros lectores."""

import http.server
import io
import json
import os
import secrets
import segno
import shiboken6
import shutil
import subprocess
import threading
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QMenu, QPlainTextEdit, QSizePolicy, QVBoxLayout
from datetime import datetime
from lnc.motor import convert, design, faithful
from lnc.motor.publication import left_out
from lnc.qt import qtk, theme
from lnc.qt.qtk import StatusLabel, button as _button, label as _label, menu_button as _menu_button, messagebox, row as _row
from lnc.sesion.opds import Server, lan_ip as _lan_ip
from lnc.util import sidefiles, system
from lnc.util.sidefiles import size_text as _size_text
from lnc.util.system import drives as _drives
from lnc.ventana.report import issue_key as _issue_key
from lnc.util.system import disk_reason
from pathlib import Path
from .constants import PROFILE_DEVICES
from .paths import MAX_PATH
from .quality import _quality_summary


RIGHTS = ("Tener el archivo no da derecho a traducirlo ni a publicarlo. Necesitas permiso para el texto, la traducción,\n"
          "las ilustraciones y las letras que hayas importado. Las letras que trae LightScriptor sí se pueden incluir.")
COVER_W, COVER_H = 120, 180  # px de la portada en «EPUB listo»
KINDLE_MAIL = 50_000_000  # límite de Send to Kindle por correo; la web admite hasta 200 MB


def _reader_kind(root):
    """"kindle", "kobo" o "usb" según las carpetas de la unidad."""
    root = Path(root)
    if (root / "documents").is_dir() and (root / "system").is_dir():
        return "kindle"
    return "kobo" if (root / ".kobo").is_dir() else "usb"


SEND_MINUTES = 10  # «Enviar al móvil» deja de enviar solo, por si la ventana se queda abierta


def _serve(path, host):
    """Sirve el EPUB por HTTP en un puerto libre, desde un hilo: solo lee un archivo, no usa PyMuPDF. Solo en
    server.path, con una clave al azar: cualquiera en la misma Wi-Fi (un café, una residencia) podía bajarlo
    probando puertos. server.shutdown() lo para."""
    data, name = Path(path).read_bytes(), Path(path).name

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != self.server.path:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/epub+zip")
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)  # si el móvil corta a mitad, falla aquí y no cuenta como enviado
            self.server.downloaded = True  # el panel de serie lo cuenta como enviado al cerrar la ventana

        def log_message(self, *args):
            pass  # el .exe no tiene consola: escribir en stderr (None) fallaría

    server = Server((host, 0), Handler)
    server.path, server.downloaded = f"/{secrets.token_urlsafe(8)}/{urllib.parse.quote(name)}", False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _copy_into(src, folder):
    """Copia src en folder (el lector por USB) a un .tmp y lo renombra al acabar: copiar encima dejaba truncado el EPUB
    que ya estaba si se cancelaba o se desconectaba el lector a mitad. Devuelve la ruta final."""
    dest = Path(folder) / Path(src).name
    part = convert.partial_path(dest)
    try:
        shutil.copy2(src, part)
        os.replace(part, dest)
    except OSError:
        Path(part).unlink(missing_ok=True)  # lector lleno o desconectado: que no quede el .tmp en él
        raise
    return str(dest)


def _calibre():
    """calibre.exe si está instalado: en el PATH o en su carpeta de siempre."""
    found = shutil.which("calibre")
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        if not found and os.environ.get(var) and (Path(os.environ[var]) / "Calibre2" / "calibre.exe").is_file():
            found = str(Path(os.environ[var]) / "Calibre2" / "calibre.exe")
    return found


def _sent_path():
    return sidefiles.SETTINGS.with_suffix(".envios.json")  # junto a las preferencias: vale para cualquier carpeta


def _sent_key(epub):
    return os.path.normcase(os.path.abspath(epub))


def _record_send(epub, how):
    """Apunta el último envío del EPUB al lector, para el panel de serie. Si falla no se avisa: el envío ya
    está hecho y el registro solo informa."""
    try:
        path = _sent_path()
        sent = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        sent[_sent_key(epub)] = {"how": how, "when": f"{datetime.now():%Y-%m-%d}"}
        path.parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(path, sent)
    except (OSError, ValueError, AttributeError, TypeError):
        pass


def _sent_text(epub):
    """«USB · 07/11»: cómo y cuándo se envió el EPUB por última vez, o «—»."""
    try:
        entry = json.loads(_sent_path().read_text(encoding="utf-8")).get(_sent_key(epub))
        _, month, day = entry["when"].split("-")
        return f"{entry['how']} · {day}/{month}"
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return "—"


class DeliveryMixin:
    """Abre y envía el EPUB generado a lectores y aplicaciones."""

    def sync_device(self):
        """La vista previa en el aparato del perfil (PROFILE_DEVICES), sin tocar los valores del perfil: el usuario
        pudo cambiarlos. «Personalizado» y los perfiles sin aparato dejan el que había."""
        device = PROFILE_DEVICES.get(self.profile_var.get())
        if device and self.device_var.get() != device:
            self.device_var.set(device)

    def result_dialog(self, out, problems=(), of_book=True, *, unused_total=None):
        """Tras generar: dónde quedó, cuánto pesa, qué avisos dio la revisión y, sin buscarlo, abrirlo, abrir
        su carpeta, copiarlo al lector o enviarlo al Kindle. Un solo diálogo (antes eran dos seguidos).
        of_book=False (recopilatorio, carpeta): no es el libro abierto, así que no lleva su informe de calidad."""
        problems = list(problems or ())
        low_out = str(out).lower()
        is_pdf = low_out.endswith(".pdf")
        is_epub = low_out.endswith(".epub")
        path = Path(out)
        full = str(path)  # el diálogo de guardar la da con «/»: en Windows, como en el Explorador
        is_file, kindle = path.is_file(), self.profile_var.get() == "Kindle" and is_epub
        win_title = ("PDF listo" if is_pdf else "Archivo exportado" if not is_epub
                     else "EPUB guardado con avisos" if problems else "EPUB listo")
        win, column = self.dialog(win_title)
        win.setMinimumWidth(theme.DIALOG["s"][0])
        column.setSpacing(theme.SPACE["section"])
        details = QVBoxLayout()
        details.setSpacing(theme.SPACE["tight"])
        head = _row(spacing=theme.SPACE["section"] + theme.SPACE["tight"])
        picture = QPixmap()
        if is_file and is_epub and picture.loadFromData(faithful.cover_data(path)):
            ratio = win.devicePixelRatioF()
            picture = picture.scaled(round(COVER_W * ratio), round(COVER_H * ratio), Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            picture.setDevicePixelRatio(ratio)
            cover = QLabel(objectName="cover")
            cover.setPixmap(picture)
            cover.setAccessibleName("Portada")
            head.addWidget(cover, 0, Qt.AlignmentFlag.AlignTop)
        head.addLayout(details, 1)
        column.addLayout(head)
        # check_epub solo dice si el EPUB abre bien: «Revisado: sin problemas» se leía como «el libro está bien»
        details.addWidget(_label("PDF maquetado." if is_pdf else "Archivo exportado." if not is_epub
                                 else "La revisión encontró avisos" if problems
                                 else "EPUB válido: los lectores lo abrirán." if is_file else "Conversión terminada.",
                                 "warn" if problems else "title"))
        name = _label(path.name or full, "section")
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setWordWrap(True)
        name.setToolTip(full)
        name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details.addWidget(name)
        if path.name and path.parent != path:
            folder = StatusLabel(objectName="muted")  # recortada por el medio: la ruta larga no estira la ventana
            folder.elide = Qt.TextElideMode.ElideMiddle
            folder.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            folder.setText(str(path.parent))
            details.addWidget(folder)
        if is_file:
            size = path.stat().st_size
            details.addWidget(_label(_size_text(size), "muted"))
            if kindle and size > KINDLE_MAIL:
                heavy = _label("Pasa de 50 MB: por correo no llega al Kindle; usa la web de Send to Kindle "
                               "(hasta 200 MB).", "muted")
                heavy.setWordWrap(True)
                details.addWidget(heavy)
        # Lo que queda por mirar, en una tarjeta: una fila por asunto, con su botón a la derecha
        checks = QFrame(objectName="card")
        rows = QVBoxLayout(checks)
        rows.setContentsMargins(theme.SPACE["section"], theme.SPACE["pad"], theme.SPACE["pad"], theme.SPACE["pad"])
        rows.setSpacing(theme.SPACE["gap"])
        if is_file and of_book and self.book:
            from lnc.ventana import compare, fidelity, publication
            both = is_pdf and str(self.pdf).lower().endswith(".pdf")
            rows.addLayout(_row(_button("Comprobar para publicar…", lambda: publication.validate(self, out, parent=win)),
                                _button("Comparar con el original…", lambda: fidelity.choose(self, out, win) if both
                                        else compare.choose(self, out)), 1))
        if is_file and is_epub and not problems and of_book and self.book:
            # Lo pendiente del libro, con el texto de la barra de abajo y una vía directa al informe
            quality = _quality_summary([i for i in self.quality_report() if _issue_key(i) not in self.ignored])
            if quality:
                rows.addLayout(_row(_label(f"Informe de calidad: {quality}"), 1, _button("Ver informe", self.quality)))
        if is_file and of_book and self.book and (dropped := self.dropped_images()):
            title, detail = left_out([self.book.blocks[k].page for k in dropped])
            note = _label(title)
            note.setToolTip(detail)
            rows.addLayout(_row(note, 1, _button("Ver en la lista", lambda: (win.close(), self.show_dropped()))))
        if is_file and of_book and (note := self.unused_note(out, unused_total)):
            rows.addLayout(_row(_label(note), 1, _button("Ver archivos", self.unused_dialog)))
        # Fuentes del equipo incrustadas (texto inline, estilos con nombre o archivo propio): tamaño y licencias
        try:
            sys_fonts = convert.embedded_system_fonts(out) if is_file and is_epub else []
        except (zipfile.BadZipFile, OSError):
            sys_fonts = []
        if sys_fonts:
            font_text, font_tip = convert.embedded_fonts_summary(sys_fonts)
            font_note = _label(font_text)
            font_note.setTextFormat(Qt.TextFormat.PlainText)
            font_note.setWordWrap(True)
            font_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            if font_tip != font_text:
                font_note.setToolTip(font_tip)
            rows.addWidget(font_note)
        # Accesibilidad aparte: el libro abre igual, son avisos para lectores de pantalla (alt, lang, role)
        try:
            access = convert.check_accessibility(out) if is_file and is_epub else []
        except (zipfile.BadZipFile, OSError):
            access = []  # lo que no es un zip ya lo dice check_epub en «problems»
        listings = []

        def folded(text, lines):
            """Una fila de la tarjeta con su lista, que «Ver» despliega debajo."""
            listing = QPlainTextEdit("\n".join(lines))
            listing.setReadOnly(True)
            listing.setMinimumHeight(100)
            listing.hide()
            show = _button("Ver", lambda: (listing.setVisible(listing.isHidden()),
                                           show.setText("Ocultar" if listing.isVisible() else "Ver")))
            rows.addLayout(_row(_label(text), 1, show))
            listings.append(listing)

        if access:
            folded(f"Accesibilidad: {len(access)} aviso{'s' if len(access) > 1 else ''} para lectores de pantalla", access)
        # Solo lo grave para el lector elegido; el resto está en «Diseñar plantilla…», pestaña «Compatibilidad»
        own = ({"overrides": self.book.css_overrides, "origin": self.book.origin}
               if of_book and self.book and self.book.origin and not self.epub_rebuilt() else {})
        try:
            compat = [w for w in design.check_reader_compatibility(path, self.profile_var.get(), **own)
                      if w.severity == "Grave"] if is_file and is_epub else []
        except (zipfile.BadZipFile, OSError):
            compat = []
        if compat:
            folded(f"Compatibilidad: {len(compat)} aviso{'s' if len(compat) > 1 else ''} importante"
                   f"{'s' if len(compat) > 1 else ''} al leerlo",
                   [f"{w.reader} · {w.file}: {w.message} {w.suggestion}" for w in compat])
        details.addStretch(1)
        if rows.count():
            details.addSpacing(theme.SPACE["pad"])
            details.addWidget(checks)
        else:
            checks.deleteLater()
        if problems:
            found = QPlainTextEdit("\n".join(problems[:15]) + ("\n…" if len(problems) > 15 else ""))
            found.setReadOnly(True)
            found.setMinimumHeight(120)
            column.addWidget(found)
        for listing in listings:
            column.addWidget(listing)
        if is_file:
            rights = _label("Antes de publicarlo o compartirlo, comprueba tus derechos.", "muted")
            rights.setToolTip(RIGHTS)
            column.addWidget(rights)
        left, right = [], []
        if is_file:
            open_lbl = "Abrir PDF" if is_pdf else "Abrir EPUB" if is_epub else "Abrir archivo"
            right.append(_button(open_lbl, lambda: self.open_external(out, win), "primary"))
        left.append(_button("Abrir carpeta", lambda: self.open_external(out, win, folder=True)))
        if is_file and (is_epub or is_pdf):
            left.append(_button("Enviar al móvil…", lambda: self.send_to_phone(out)))
            for root, label in _drives():
                if _reader_kind(root) == "kindle" and not is_pdf:  # el Kindle no lee EPUB por USB: Send to Kindle
                    kindle = True
                    column.addWidget(_label(f"{label} ({root[:2]}) es un Kindle: no lee EPUB por USB. "
                                            "Usa «Enviar a Kindle…».", "muted"))
                    continue
                left.append(_button(f"Copiar a {label} ({root[:2]})", lambda r=root: self.copy_to(out, r, win)))
            if kindle:
                left.append(_button("Enviar a Kindle…", lambda: self.send_to_kindle(out, win)))
            # Calibre y EPUBCheck en «Más» para no juntar seis botones en una sola fila
            more_menu = QMenu(win)
            more_menu.setToolTipsVisible(True)
            if _calibre():
                more_menu.addAction("Añadir a Calibre", lambda: self.add_to_calibre(out))
            if not is_pdf:
                check = more_menu.addAction("Validar con EPUBCheck", lambda: self.validate_epub(out, win))
                check.setToolTip("El validador oficial de EPUB del W3C: lo que aceptan las tiendas y los lectores exigentes")
            if more_menu.actions():
                left.append(_menu_button("Más", more_menu))
        right.append(_button("Cerrar", win.close))
        column.addLayout(_row(*left, 1, *right))

        win.show()
        self.result_window = win

    def copy_to(self, out, root, win):
        """Copia el EPUB al lector, en Books/ si la tiene, en el proceso de trabajo (USB lento)."""
        folder = Path(root) / "Books" if (Path(root) / "Books").is_dir() else Path(root)
        if self.run(_copy_into, (str(out), str(folder)),
                    lambda dest: (_record_send(out, "USB"), messagebox.showinfo("Copiado", f"EPUB copiado en:\n{dest}")),
                    busy="Copiando…", partial=[convert.partial_path(folder / Path(out).name)]):
            win.close()

    def send_to_phone(self, out, ip=None):
        """Sirve el EPUB a la red local y muestra su QR: el móvil lo descarga sin cable. Al cerrar la
        ventana se apaga el servidor. ip: solo para las pruebas (127.0.0.1 no es una red local)."""
        if not ip and _lan_ip().startswith("127."):
            messagebox.showerror("Enviar al móvil", "No hay red local: conecta el equipo a la Wi-Fi.")
            return
        ip = ip or _lan_ip()
        try:
            server = _serve(out, ip)
        except OSError as e:
            messagebox.showerror("Enviar al móvil", f"No se pudo enviar: {disk_reason(e)}")
            return
        url = f"http://{ip}:{server.server_port}{server.path}"
        png = io.BytesIO()
        segno.make(url).save(png, kind="png", scale=8, border=4)
        pixmap = QPixmap()
        pixmap.loadFromData(png.getvalue(), "PNG")
        win, column = self.dialog("Enviar al móvil")
        qr = QLabel()
        qr.setPixmap(pixmap)
        qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(qr)
        link = _label(url, "title")
        link.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(link)
        column.addWidget(_label("Escanea el código con el móvil conectado a la misma Wi-Fi, o escribe la dirección\n"
                                "en su navegador. Si Windows pregunta en el Firewall, permite el acceso.\n"
                                f"Al cerrar esta ventana, o a los {SEND_MINUTES} minutos, deja de enviarse.", "muted"))
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.finished.connect(lambda _: (server.shutdown(), server.server_close(),
                                        server.downloaded and _record_send(out, "Wi-Fi")))
        win.show()
        qtk.after(SEND_MINUTES * 60_000, lambda: shiboken6.isValid(win) and win.isVisible() and win.close())
        self.phone_window = win, server

    def add_to_calibre(self, out):
        """calibre.exe con un libro lo añade a su biblioteca, también si Calibre ya está abierto."""
        try:
            subprocess.Popen([_calibre(), str(out)])
        except OSError as e:
            messagebox.showerror("Añadir a Calibre", f"No se pudo abrir Calibre: {disk_reason(e)}")
            return
        _record_send(out, "Calibre")
        self.status.setText("Enviado a Calibre: lo añade a su biblioteca.")

    def send_to_kindle(self, out, win):
        """Send to Kindle no tiene API pública: se abre su web y el archivo, seleccionado, para arrastrarlo."""
        webbrowser.open("https://www.amazon.com/sendtokindle")
        _record_send(out, "Kindle (web)")  # la web de Amazon no confirma el envío: se apunta al abrirla
        self.open_external(out, win, folder=True)

    def open_external(self, path, win=None, folder=False):
        # Making Magic: Windows y los visores (Foxit) no abren una ruta de MAX_PATH o más; daban «no se encuentra»
        target, long_path = Path(path), len(str(path)) >= MAX_PATH
        try:
            if folder:
                # con ruta larga, «/select» tampoco encuentra el archivo: la carpeta a secas
                system.show_in_folder(target, select=not long_path)
            else:
                system.open_file(path)
        except OSError as e:
            if long_path and target.exists():
                if messagebox.askyesno(
                        "No se pudo abrir",
                        f"El archivo se guardó bien, pero su ruta tiene {len(str(path))} caracteres y Windows no "
                        f"abre archivos con rutas de {MAX_PATH} o más: los lectores de PDF y EPUB tampoco lo abren ahí.\n\n"
                        f"{path}\n\nMuévelo a una carpeta más corta o acorta su nombre. ¿Abrir su carpeta?"):
                    system.show_in_folder(target, select=False)
            else:
                messagebox.showerror("Error", f"No se pudo abrir:\n{path}\n\n{e}")
        if win is not None:
            win.close()
