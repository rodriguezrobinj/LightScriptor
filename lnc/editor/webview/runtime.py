"""Chromium antes de la primera vista: si está, el esquema epub:// y con qué se dibuja (tarjeta gráfica o procesador)."""
import json
import logging
import os
import sys

from lnc.util import sidefiles

try:
    if sys.platform == "linux":  # PySide 6.12 se cae allí si, además, hay un filtro de eventos de Python en toda la aplicación
        raise ImportError("Chromium no se usa en Linux")
    from PySide6.QtCore import Qt
    from PySide6.QtWebEngineCore import QWebEngineScript, QWebEngineUrlScheme
    from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401  (de las DLL que pueden faltar)
    AVAILABLE, ERROR = True, ""
    # Mundo aislado para el JS de la app: inaccesible para scripts del EPUB y operativo con JS de página apagado
    WORLD = QWebEngineScript.ScriptWorldId.ApplicationWorld
except ImportError as e:  # sin PySide6-WebEngine (o sin una de sus DLL): la vista previa sigue con MuPDF
    AVAILABLE, ERROR, WORLD = False, str(e), 0

SCHEME = b"epub"

_prepared = False

LOG = logging.getLogger("chromium")  # registro.log: lo que falla dentro de Chromium

draws = None  # ¿la página se pinta de verdad? None: aún sin comprobar (EpubView.check_drawn)


def software():
    """¿Dibuja el procesador (el Direct3D por software de Windows) en vez de la tarjeta gráfica? Sin pantalla
    (pruebas), siempre: ahí la gráfica pierde su contexto y la página carga, pero no se pinta. Con ella, si se eligió
    en «Opciones» o si una sesión anterior la vio en blanco (not_drawn). LNC_WEB_SOFTWARE=1 o 0 manda sobre todo."""
    forced = os.environ.get("LNC_WEB_SOFTWARE")
    if forced:
        return forced != "0"
    if os.environ.get("QT_QPA_PLATFORM", "").startswith("offscreen"):
        return True
    try:
        return json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get("web_software") is True
    except (OSError, ValueError, AttributeError):
        return False


def not_drawn():
    """La gráfica no pinta las páginas: queda en ajustes.json para que la próxima vez las dibuje el procesador."""
    global draws
    draws = False
    LOG.error("La tarjeta gráfica no dibuja las páginas de Chromium: la próxima vez las dibujará el procesador")
    try:
        saved = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")) if sidefiles.SETTINGS.exists() else {}
        sidefiles.write_json(sidefiles.SETTINGS, {**saved, "web_software": True})
    except (OSError, ValueError, TypeError):  # si no se pueden leer, no se pisan: queda la casilla de «Opciones»
        LOG.warning("No se pudo guardar «Dibujar sin la tarjeta gráfica»", exc_info=True)


def prepare():
    """Lo que Chromium necesita antes de la QApplication: el esquema epub://, OpenGL compartido y con qué dibujar."""
    global _prepared
    if not AVAILABLE or _prepared:
        return
    if software():
        os.environ.setdefault("QSG_RHI_PREFER_SOFTWARE_RENDERER", "1")
    from PySide6.QtCore import QCoreApplication
    scheme = QWebEngineUrlScheme(SCHEME)
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Path)
    # Sin LocalAccessAllowed: un EPUB no debe poder cargar file:// del equipo
    scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.LocalScheme)
    QWebEngineUrlScheme.registerScheme(scheme)
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    _prepared = True


def _alive(view, fn):
    """La respuesta de Chromium para view, si view sigue: llega tarde, a veces con el editor ya cerrado y la vista
    borrada («Internal C++ object (EpubView) already deleted»)."""
    import shiboken6
    return lambda result: fn(result) if shiboken6.isValid(view) else None


def available():
    """¿Se puede usar Chromium? LNC_SIN_CHROMIUM=1 lo apaga (las pruebas de la vista de MuPDF, que es síncrona)."""
    return AVAILABLE and _prepared and not os.environ.get("LNC_SIN_CHROMIUM")
