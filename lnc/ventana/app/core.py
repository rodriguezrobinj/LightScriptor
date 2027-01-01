"""Reúne la ventana principal, su arranque y la composición de sus herramientas."""

import multiprocessing
import os
import shiboken6
import sys
import tempfile
import traceback
import webbrowser
from PySide6.QtCore import QEvent, QRectF, QSize, QTimer, Qt
from PySide6.QtGui import QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)
from lnc.motor import convert, grammar
from lnc.qt import qtk, theme
from lnc.qt.qtk import (
    Dialog,
    StatusLabel,
    ask_line as _ask_line,
    button as _button,
    label as _label,
    lock as _lock,
    menu_button as _menu_button,
    messagebox,
    row as _row,
)
from lnc.sesion.fields import FIELD_DEFAULTS
from lnc.util import registro, sidefiles
from lnc.util.sidefiles import APP_NAME
from lnc.ventana import assistant, options, tour, translation, workspaces
from lnc.ventana.pages import DEVICES
from lnc.ventana.workspaces import BOTH, EPUB, PDF, THREE, WORD
from pathlib import Path
from .backups import BackupMixin
from .chapters import ChapterMixin
from .constants import FONT_CHOICES, ICON, KEYS, KIND_COLOR, LOG, PROFILES, THUMB_HEIGHT
from .conversion import WATCH_MS
from .delivery import DeliveryMixin
from .editing import EditingMixin
from .epubcheck import EpubCheckMixin
from .files import FilesMixin
from .grammar_tools import GrammarMixin
from .help import DONATE, HelpMixin, SHORTCUTS
from .home import HomeMixin, OPEN_TIP
from .images import ImageMixin
from .metadata import MetadataMixin, _combo, _fold_icon
from .paths import _sweep_temp
from .input_formats import DROP_EXTS
from .preview import PreviewMixin
from .privacy import PrivacyMixin
from .quality import QualityMixin
from .review import ReviewMixin
from .search import SearchMixin, _FindHits
from .settings import SettingsMixin
from .session import SessionMixin
from .start import _log_start
from .word_view import WordViewMixin
from .workers import WorkerMixin


def _dropped_pdf(mime):
    """El primer libro compatible de lo que se suelta sobre la ventana."""
    for url in mime.urls() if mime.hasUrls() else []:
        path = url.toLocalFile()
        if path.lower().endswith(DROP_EXTS) and Path(path).is_file():
            return path
    return None


class Window(QMainWindow):
    """Ventana principal: pasa a App el cierre (puede cancelarlo) y el PDF que se suelta encima."""
    on_close = on_drop = None

    def __init__(self):
        qtk.app()  # sin QApplication, Qt aborta el proceso al crear la ventana, sin decir nada
        super().__init__()
        self.setAcceptDrops(True)
        self.caption = None

    def showEvent(self, event):
        qtk.use_caption(self)  # barra de título del tema (la de Windows 10 era negra)
        super().showEvent(event)

    def nativeEvent(self, kind, message):
        handled, result = qtk.caption_event(self, kind, message)
        return (handled, result) if handled else super().nativeEvent(kind, message)

    def closeEvent(self, event):
        if self.on_close:  # App.close decide. Su root.close() de dentro no cierra (Qt no cierra dos veces a la
            event.setAccepted(bool(self.on_close()))  # vez): la X de la barra pedía un segundo clic

    def dragEnterEvent(self, event):
        if _dropped_pdf(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = _dropped_pdf(event.mimeData())
        if path and self.on_drop:
            event.acceptProposedAction()
            self.on_drop(path)


def _skeleton_rows(tree):
    """Barras de la lista mientras se analiza: tipo, título de largo variado, lectura y página."""
    def bars(width, height):
        step, header = tree.fontMetrics().height() + 8, tree.header()
        rects = []
        for row in range(height // step):
            y = row * step + step / 2 - 5
            for n in range(4):
                x, w = header.sectionPosition(n), header.sectionSize(n)
                if n == 1:  # el título, alineado a la izquierda y de largo distinto en cada fila
                    rects.append(QRectF(x + 8, y, (w - 16) * (0.4 + 0.12 * (row * 3 % 5)), 10))
                else:
                    rects.append(QRectF(x + w * 0.25, y, w * 0.5, 10))
        return rects
    return bars


def _skeleton_page(view):
    """Barras de una hoja de vista previa mientras se analiza: un título y párrafos de líneas."""
    def bars(width, height):
        w, h = view.size_
        left = (width - w) / 2  # la hoja va centrada arriba (Preview)
        rects, y, n = [QRectF(left + w * 0.25, h * 0.08, w * 0.5, 12)], h * 0.08 + 34, 0
        while w and y + 8 < h * 0.94:
            n += 1
            rects.append(QRectF(left + w * 0.1, y, w * 0.8 * (0.55 if n % 6 == 0 else 1), 7))
            y += 22 if n % 6 == 0 else 14
        return rects
    return bars


def _skeleton_strip(width, height):
    """Miniaturas de la tira mientras se analiza, donde irán las de verdad (Strip: márgenes 4, separación 6)."""
    thumb = int(THUMB_HEIGHT * 0.71)
    return [QRectF(4 + n * (thumb + 6), 4, thumb, THUMB_HEIGHT) for n in range(width // (thumb + 6) + 1)]


class App(
    ReviewMixin, PreviewMixin, ChapterMixin, FilesMixin, WorkerMixin, QualityMixin,
    GrammarMixin, ImageMixin, MetadataMixin, EditingMixin, SearchMixin, DeliveryMixin,
    EpubCheckMixin, SettingsMixin, HelpMixin, HomeMixin, BackupMixin, SessionMixin, WordViewMixin, PrivacyMixin,
):
    def __init__(self, root, host=None):
        self.root, self.book, self.pdf = root, None, None
        self.host = host                       # ventana con pestañas (tabs.Shell) que la lleva, o None
        # Detrás de otra pestaña: su trabajo acabado (held) y sus ventanas (tucked) esperan a que se vuelva
        self.resting, self.held, self.tucked = False, None, []
        self.events = multiprocessing.Queue()  # el proceso de trabajo envía aquí progreso y resultado
        self.done = None                       # qué hacer con el resultado del trabajo en curso
        self.latest = None                     # último progreso (hecho, total) pendiente de pintar
        self.partial = None                    # archivos a medio escribir del trabajo en curso (ver run)
        self.args_file = ""                    # datos del trabajo en curso, para el proceso (ver run)
        self.reports = {}                      # informes de calidad ya calculados (ver quality_report)
        self.quality_due = False               # el botón de calidad se pondrá al día enseguida (update_quality, show_book)
        self.quality_busy = False              # un hilo calcula el informe del botón (refresh_quality)
        self.editor_save = None                # guarda y cierra el cuadro de edición abierto
        self.view = None                       # última posición del scroll de la lista
        self.pdf_doc = None                    # PDF abierto para la vista previa
        self.preview_path = os.path.join(tempfile.gettempdir(), f"lnepub-vista-{os.getpid()}-{id(self)}.epub")
        _sweep_temp()
        # Lo que se escribió en preview_path y ese EPUB ya maquetado ((ancho, alto), documento, páginas): un
        # cambio pedía la vista previa hasta 4 veces y maquetarla cada vez paraba la ventana medio segundo
        self.preview_key, self.preview_doc = None, None
        self.preview_faithful = False  # la vista previa del EPUB es una copia fiel (book.origin): sin portada de la app
        self.pdf_page = 0                      # página del PDF que muestra la vista previa (desde 0)
        self.highlight = None                  # (página, rectángulo) del título seleccionado
        self.epub_page, self.epub_pages = 0, 0  # página mostrada y total de la sección en el EPUB
        self.epub_cut = False                  # la sección seleccionada está en "Quitar"
        self.epub_message = ""                 # aviso de la vista previa del EPUB si la sección no va
        self.thumbs = {}                       # miniaturas dibujadas: página -> tamaño
        self.sep_icon_memo = {}                # miniaturas de iconos separadores en la columna Título
        self.thumb_job = 0                     # tanda de miniaturas en curso (para cancelarla)
        self.wide = set()                      # filas de ilustraciones dobles (apaisadas)
        self.history = []                      # para deshacer: [(fila, tipo, título) de antes] o copia antes de editar texto
        self.busy = ""                         # qué dice la barra de estado mientras avanza el trabajo
        self.status_before = ""                # y qué decía antes de empezar
        self.work_bar = None                   # la barra del trabajo, si está en la ventana que lo pidió (qtk.WorkBar)
        self.stopped = None                    # a quién se avisa si se cancela o falla
        self.edits, self.analyzed = [], 0      # textos editados [(inicio, fin, texto)] y bloques del análisis
        self.anchor_cache = {}  # libro de trabajo de las anclas de la revisión (review_migrate._edit_anchors)
        self.find_target = None                # (página, texto) que la vista previa debe mostrar tras buscar
        self.next_page = 0                     # página de la sección del EPUB al seleccionarla (◀ desde la siguiente: la última)
        self.epub_anchor = None                # (bloque, página, fila) al que volvió el último cambio de lector
        self.settings = {}                     # preferencias guardadas (SETTINGS)
        self.last_problems = None              # avisos del último EPUB generado (para el panel de serie)
        self.book_score = None                 # nota del informe de calidad, para la tarjeta de la biblioteca
        self.library_memo = {}                 # lo leído de cada revisión para la biblioteca (library.volume)
        self.drag_source = None                # fila que se arrastra para moverla
        self.text_editor = None                # editor de texto abierto (TextEditor), si lo hay
        self.spare_editor = None               # ventana de edición oculta, lista para otro capítulo
        self.editor_steps = None               # lo que falta por hacer de ella (prepare_editor)
        self.result_window = None              # diálogo del último EPUB generado
        self.epub_output, self.unused_removed = "", []
        self.toc_window = None                 # diálogo «Configurar índice…»
        self.template_window = None            # diálogo «Diseñar plantilla…»
        self.matches = []                      # resultados de la búsqueda: (bloque, página, texto)
        self.dark = False                      # tema oscuro activo
        self.proc = None
        self.standby = None                    # proceso de trabajo ya arrancado para el siguiente (warm_worker)
        self.jobs = None  # la cola de encargos del proceso preparado que trabaja
        self.book_lock = self.lock_key = None  # candado del libro abierto (ver lock_book)
        self.closed = False                    # ventana cerrada: lo diferido (miniaturas, repintar) ya no se hace
        self._description = ""                 # sinopsis (propiedad description)
        self.replacements = []                 # [[buscar, reemplazo]]; se editan en su propio cuadro
        self.template = {}                     # plantilla de «Diseñar plantilla…» (convert.template_css)
        self.word_goal = 0                     # meta de palabras de este libro
        self.stage = "Importado"
        self.timeline = []
        self.speakers = {}                     # quién habla, corregido a mano: {seña del párrafo (dialogue.spots): personaje}
        self.backup_timer, self.backup_seen, self.backup_since = None, None, 0.0
        self.translation_origins = {}          # motor -> huellas de los textos que se aplicaron a este libro
        self.publication_ignored = []         # comprobaciones del «Centro de publicación» ignoradas en este libro
        self.publish_profile = None           # perfil con que se comprueba lo que se está generando
        self.words = []                        # diccionario de la serie: palabras que la ortografía da por buenas
        self.glossary = []                     # glosario de la serie: los nombres como deben ir
        self.tr_glossary = []                  # glosario de traducción de la serie: [[original, traducción]]
        self.grammar_rules = []                # reglas y excepciones de gramática de la serie (grammar_rules.clean)
        self.snippets = []                     # fragmentos reutilizables de la serie: [{"name": str, "lines": [str]}]
        self.tr_notes = ""                     # personajes y estilo para la IA que traduce, de la serie
        self.tr_cards = {}                     # y la ficha de cada término y personaje (series.cards)
        self.comments = []                     # comentarios del revisor: {"text", "page", "note"}; no van al EPUB
        self.marks = []                        # marcadores «por revisar»: {"k", "text", "page", "note"}; no van al EPUB
        self.mark_prints = {}                  # (id, html, tamaño de imagen) de un bloque -> su mark_print
        self.editor_at = None                  # bloque del cursor al cerrar el editor: «Lo dejaste en…»
        # _history_key de un capítulo aceptado en el editor -> [el de antes, para su deshacer; el del principio, para
        # «Ver todos los cambios»], como _history_delta. Va en la revisión: sigue al cerrar la aplicación
        self.editor_history = {}
        self.work = {}                         # trabajo en el editor por día: {"AAAA-MM-DD": {"minutes", …}}
        self.alts = {}                         # descripciones de ilustraciones: {convert.image_key: texto}
        # {image_key de una ilustración limpia: {"source": archivo de la original, "recipe": artwork.apply_recipe}}
        self.art_recipes = {}
        # Proceso de las miniaturas de recientes y archivos ya probados (self.thumbs es la tira de páginas)
        self.recent_thumbs, self.thumbs_tried = None, set()
        self.ignored = []                      # avisos del informe que no se muestran (_issue_key)
        self.unknown = set()                   # palabras desconocidas de la última revisión ortográfica
        self.spell_server = None               # hilo de ortografía del editor (spell_process)
        self.lt_server = None                  # LanguageTool local: (proceso, dirección, registro), uno por sesión
        self.recording = None                  # el audiolibro que se está grabando (sesion.audiobook.Recording)
        self.sync_seen = (None, 0.0)           # (revisión, cuándo) la última vez que se miró si había que subirla
        self.plugin_found = (None, [])         # (libro, lo que le encontró cada complemento): plugins.issues
        self.grammar_memo = (None, [])         # (lo que mira grammar_issues, sus avisos)
        # ("page", n), ("file", ruta), ("image", su image_key), ("text", "") o None: la que eligió el análisis
        self.cover_choice, self.cover_lost = None, False
        self.device_var, self.dark_var = qtk.Var('E-reader 6"'), qtk.Var(False)
        self.theme_var = qtk.Var("Sistema")
        for name, value in FIELD_DEFAULTS.items():  # los campos de la revisión, con sus valores de fábrica
            setattr(self, f"{name}_var", qtk.Var(value))
        self.separator_before = "Según el estilo"  # al cancelar «Icono propio» sin icono, se vuelve a este
        self.contents_var.listeners.append(lambda: self.book is not None and self.contents_row())  # su fila
        for _sep_var in (self.style_var, self.separator_var, self.separator_icon_var, self.separator_color_var):
            _sep_var.listeners.append(lambda: self.book is not None and self.refresh_break_icons(sync_labels=True))
        for _head_var in (self.style_var, self.title_style_var, self.font_var, self.font_file_var,
                          self.heading_font_var, self.heading_font_file_var):
            _head_var.listeners.append(lambda: self.text_editor is not None and not self.text_editor.closed
                                       and self.text_editor.apply_heading_style())
        # Un EPUB de entrada: lo que tenía con el otro «Diseño de EPUB importados» (switch_epub_style)
        self.epub_looks, self.linking_styles, self.style_last = {}, False, "Clásico"
        self.style_var.listeners.append(self.style_changed)
        self.epub_style_var.listeners.append(self.epub_style_changed)
        self.echoes_var = qtk.Var(False)  # avisos de estilo en el informe: muchos avisos, solo si se piden
        self.quality_language_var = qtk.Var(True)  # avisos de lengua en el informe: activados por defecto

        root.setWindowTitle(APP_NAME)
        root.on_close, root.on_drop = self.close, self.open_path
        if ICON.exists():
            root.setWindowIcon(QIcon(str(ICON)))
        # A la medida de la pantalla libre: en 1366×768 con la barra de tareas, «Generar EPUB» debe verse
        area = root.screen().availableGeometry()
        # (setGeometry no cuenta la barra de título: unos 32 px encima y 8 de borde debajo)
        width, height = min(1300, area.width() - 20), min(760, area.height() - 48)
        root.setGeometry(area.x() + 10, area.y() + 34, width, height)  # el tamaño al restaurarla
        root.setWindowState(Qt.WindowState.WindowMaximized)  # se abre ocupando la pantalla
        sys.excepthook = self.on_error  # un fallo en un botón o atajo se apunta y se avisa

        central = QWidget()
        root.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Barra superior
        top = QFrame(objectName="topBar")
        self.open_btn = _button("Abrir libro…", self.open_pdf)
        self.open_btn.setToolTip(OPEN_TIP)
        self.batch_btn = _button("Convertir carpeta…", self.convert_folder)
        self.recent_menu = QMenu(root)
        tools = QMenu(root)
        from lnc.ventana import audiobook, bible_panel, bilingual, catalog, compare, fidelity, grammar_panel, learning, narrative, plugins, projects, publication as publishing, recipes, scan_editor, sync
        publication = tools.addMenu("Publicación y proyectos")
        publication.addAction("Comparar ediciones…", lambda: compare.choose(self))
        publication.addAction("Comparar dos PDF…", lambda: fidelity.choose(self))
        publication.addAction("Recetas y automatización…", lambda: recipes.show(self))
        publication.addAction("Abrir proyecto portátil…", lambda: projects.restore(self))
        publication.addAction("Copias automáticas…", lambda: projects.copies(self))
        publication.addAction("Sincronización (WebDAV)…", lambda: sync.show(self))
        publication.addAction("Compartir biblioteca (OPDS)…", lambda: catalog.show(self))
        publication.addAction("Lo aprendido de tus correcciones…", lambda: learning.show(self))
        if projects.association.available():
            linked = publication.addAction("Abrir los .lncproj con doble clic")
            linked.setCheckable(True)
            publication.aboutToShow.connect(lambda: linked.setChecked(projects.association.registered()))
            linked.triggered.connect(lambda on: projects.associate(self, on))
        # Las que trabajan sobre el libro abierto: ocultas sin libro (update_chrome), no un aviso al pulsarlas
        self.book_actions = [tools.addAction(text, action) for text, action in (
            ("Ir al capítulo…\tCtrl+G", self.goto_chapter), ("Informe de calidad…", self.quality),
            ("Ortografía…", self.spelling),
            ("Reemplazos…", self.edit_replacements), ("Glosario…", self.edit_glossary),
            ("Página de personajes…", self.character_page), ("Ilustraciones…", self.images_dialog),
            ("Archivos sin uso…", self.unused_dialog),
            ("Configurar índice…", self.configure_toc),
            ("Diseñar plantilla…", self.design_template),
            ("Traducir…", self.translate_book),
            ("Editor bilingüe…", lambda: bilingual.choose(self)),
            ("Versiones…", self.versions))]
        export_menu = tools.addMenu("Exportar como")
        self.book_actions.append(publication.addAction("Centro de publicación…", lambda: publishing.review(self)))
        self.book_actions.append(publication.addAction("Guardar copia portátil…", lambda: projects.save(self)))
        self.book_actions.append(publication.addAction("Estado editorial…", lambda: projects.stage(self)))
        self.book_actions.append(publication.addAction("Gramática avanzada…", lambda: grammar_panel.show(self)))
        self.book_actions.append(publication.addAction("Biblia de serie…", lambda: bible_panel.show(self)))
        self.book_actions.append(publication.addAction("Audiolibro…", lambda: audiobook.show(self)))
        self.book_actions.append(publication.addAction("Historia y personajes…", lambda: narrative.show(self)))
        export_menu.addAction("Word (.docx)…", self.export_docx)
        export_menu.addAction("Markdown (.md)…", lambda: self.export_text(markdown=True))
        export_menu.addAction("Texto plano (.txt)…", lambda: self.export_text(markdown=False))
        export_menu.addAction("Página web (.html)…", self.export_html)
        export_menu.addAction("PDF anotado con las correcciones…", self.export_annotated)
        plugins.fill_menus(self, publication.addMenu("Complementos"), export_menu)
        self.book_actions.append(export_menu.menuAction())
        self.book_actions.append(tools.addSeparator())
        tools.addAction("Nuevo libro desde cero…", self.new_book)
        tools.addAction("Abrir carpeta de capítulos…", self.open_chapters_folder)
        tools.addAction("Escaneo y texto…", lambda: scan_editor.show(self))
        tools.addAction("Panel de serie…", self.series_panel)
        tools.addAction("Libros revisados con esta versión…", self.review_summary)
        tools.addAction("Volumen recopilatorio…", self.omnibus)
        tools.addAction("Vigilar una carpeta…", self.watch_folder)
        tools.addSeparator()
        tools.addAction("Paleta de comandos…\tCtrl+Mayús+P", self.open_palette)
        self.options_action = tools.addAction("Opciones…\tCtrl+,", lambda: self.open_options())
        self.all_tools_action = tools.addAction(workspaces.SHOW_ALL, lambda: self.desk.set_level(workspaces.FULL))
        # Aparte: con libro, Herramientas no cabía en una pantalla de 768 px y su final quedaba tapado
        help_menu = QMenu(root)
        help_menu.addAction("Atajos de teclado…\tF1", self.show_shortcuts)
        help_menu.addAction("Asistente de inicio…", lambda: assistant.show(self))
        help_menu.addAction("Recorrido inicial…", lambda: tour.show(self))
        help_menu.addAction("Registro de la aplicación", self.open_log)
        help_menu.addAction("Buscar actualizaciones…", self.check_updates)
        help_menu.addAction("Motores de traducción y condiciones de uso…", self.show_engine_terms)
        help_menu.addAction("Qué sale del equipo…", self.show_privacy)
        help_menu.addAction("Licencias y código fuente", self.open_licenses)
        help_menu.addSeparator()
        support = help_menu.addMenu("Apoyar el proyecto")
        for text, url in DONATE:
            support.addAction(text, lambda url=url: webbrowser.open(url))
        self.recent_btn = _menu_button("Recientes", self.recent_menu)
        self.tools_btn = _menu_button("Herramientas", tools)
        self.help_btn = _menu_button("Ayuda", help_menu)
        self.find_btn = _button("Buscar", self.find)
        self.find_btn.setToolTip("Buscar y reemplazar en el libro (Ctrl+F)")
        self.desk = workspaces.Desk(self)
        self.desk_btn, self.quick_bar = self.desk.button, self.desk.quick
        self.home_btn = _button("Inicio", lambda: self.show_library(False))  # solo en la biblioteca (show_home_btn)
        self.home_btn.setToolTip("Volver al inicio (Esc)")
        top.setLayout(_row(self.home_btn, self.open_btn, self.batch_btn, self.recent_btn, self.tools_btn,
                           self.help_btn, self.desk_btn, self.quick_bar, self.find_btn, margins=(10, 8, 10, 8)))
        top.layout().setStretchFactor(self.quick_bar, 1)  # «Opciones…», solo en Herramientas
        outer.addWidget(top)
        QShortcut(QKeySequence("Ctrl+O"), root, self.open_pdf)
        QShortcut(QKeySequence("Ctrl+F"), root, self.find)
        QShortcut(QKeySequence("Ctrl+G"), root, self.goto_chapter)
        QShortcut(QKeySequence("Ctrl+Shift+P"), root, self.open_palette)
        QShortcut(QKeySequence("Ctrl+,"), root, lambda: self.open_options())
        QShortcut(QKeySequence("F1"), root, self.show_shortcuts)
        # En toda la ventana: tras «Editar texto…» o «Todos» el foco se queda en el botón, no en la lista.
        # Un campo de texto con el foco se queda Ctrl+Z para deshacer lo escrito en él.
        QShortcut(QKeySequence("Ctrl+Z"), root, self.undo)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self.empty_page())
        page, content = QMainWindow(), QWidget()  # recibe las herramientas acopladas a sus lados (workspaces.Desk)
        page.setCentralWidget(content)
        self.stack.addWidget(page)
        body = QVBoxLayout(content)
        body.setContentsMargins(10, 8, 10, 8)  # abajo también: la lista y la tira de páginas tocaban el borde
        body.setSpacing(8)

        # Tarjeta del libro: lo esencial a la vista; «Editar datos» despliega el resto
        card = QFrame(objectName="card")
        self.cover_thumb = QLabel()
        self.cover_thumb.setFixedSize(40, 56)
        # Recortados con «…»: un título de 2000 letras ensanchaba la ventana a 16 000 px
        self.book_title, self.book_line = StatusLabel(objectName="title"), StatusLabel(objectName="muted")
        for label in (self.book_title, self.book_line):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.data_btn = _button("Editar datos", self.toggle_data)
        # La flecha a la derecha, la misma de «Recientes» y «Herramientas» (el «▾» de texto no se parecía)
        self.data_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.data_btn.setIconSize(QSize(20, 12))  # la flecha mide 12: lo de más es el hueco con el texto (_fold_icon)
        self.data_btn.setStyleSheet("padding-right: 6px;")  # a 9 px del borde, como la de «menu» en el QSS
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(self.book_title)
        text.addWidget(self.book_line)
        row = _row(self.cover_thumb, text, self.data_btn, margins=(10, 8, 10, 8), spacing=10)
        row.setStretchFactor(text, 1)  # el sitio para el título: con un hueco elástico, el recortado quedaba en 0 px
        card.setLayout(row)
        body.addWidget(card)
        # Con barra de desplazamiento si no cabe: la tarjeta entera subía el alto mínimo de la ventana por encima de la
        # pantalla, y la ventana crecía por debajo de la barra de tareas
        self.data_panel = QScrollArea(objectName="dataScroll")
        self.data_panel.setWidget(self.book_data())
        self.data_panel.setWidgetResizable(True)
        self.data_panel.setFrameShape(QFrame.Shape.NoFrame)
        self.data_panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.data_panel.hide()  # va en el sitio de las vistas previas (toggle_data): encima, tapaba la lista
        for var in (self.title_var, self.author_var, self.publisher_var, self.lang_var, self.series_var,
                    self.volume_var):
            var.listeners.append(self.update_header)
        self.lang_timer = None
        self.lang_var.listeners.append(self.lang_changed)
        self.autosave_timer = None
        for var in self.fields().values():  # los datos del libro y sus opciones van en la revisión
            var.listeners.append(self.autosave)

        # Lista a la izquierda, vistas previas a la derecha, con divisor
        split = QSplitter(Qt.Orientation.Horizontal)
        body.addWidget(split, 1)
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.find_entry = QLineEdit(placeholderText="Buscar en el libro (Intro)")
        self.find_entry.setClearButtonEnabled(True)
        self.find_count = _label("", "muted")
        self.find_bar = QFrame(objectName="card")
        self.replace_entry = QLineEdit(placeholderText="Reemplazar por")
        self.replace_entry.setClearButtonEnabled(True)
        self.replace_entry.setMinimumWidth(150)  # en ventana pequeña los botones lo dejaban sin sitio para escribir
        # «Cerrar» con palabra: un ✕ al lado del ✕ que vacía el campo no decía cuál cierra la barra
        find_close = _button("Cerrar", self.close_find)
        find_close.setToolTip("Cerrar la búsqueda (Esc)")
        bar = QVBoxLayout(self.find_bar)
        bar.setContentsMargins(6, 4, 6, 4)
        bar.setSpacing(4)
        bar.addLayout(_row(self.find_entry, self.find_count, find_close))
        bar.addLayout(_row(self.replace_entry, _button("Reemplazar", self.replace_found),
                           _button("Reemplazar todo", lambda: self.replace_found(every=True)),
                           _button("Guardar como regla", self.save_rule)))
        self.find_results = QListWidget()
        self.find_results.setMaximumHeight(160)
        self.find_results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.find_results.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.find_hits = _FindHits(self.find_results, lambda: theme.colors(self.dark))
        self.find_results.setItemDelegate(self.find_hits)
        self.find_bar.hide()
        self.find_results.hide()
        column.addWidget(self.find_bar)
        column.addWidget(self.find_results)
        self.tree = qtk.RowList(("inc", "title", "min", "page", "ok"),
                                {"inc": "Tipo", "title": "Título", "min": "Lectura", "page": "Página", "ok": "✓"},
                                {"inc": 130, "min": 64, "page": 60, "ok": 64})  # con el margen de las flechas y «Sep. + Subtítulo»
        self.tree.setToolTip(SHORTCUTS)
        self.tree.setAccessibleName("Capítulos y secciones")
        column.addWidget(self.tree, 1)
        split.addWidget(left)
        self.views = qtk.Box()
        split.addWidget(self.views)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([470, 700])
        _lock(split)  # la lista tiene su ancho: no se arrastra el divisor
        self.left_pane = left
        qtk.watch(left, lambda e: e.type() == QEvent.Type.Resize and self.fit_tree_columns() and False)
        views = QVBoxLayout(self.views)
        views.setContentsMargins(6, 0, 0, 0)
        views.setSpacing(6)
        self.tabs = QTabBar(objectName="narrowTabs")  # cinco nombres, también en la ventana más estrecha
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setExpanding(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)  # con un panel al lado: enteros no dejarían sitio
        for view in (PDF, EPUB, WORD, BOTH, THREE):
            self.tabs.setTabData(self.tabs.addTab(""), view)
        self.name_views()
        self.show_view(BOTH)
        self.tabs.currentChanged.connect(lambda _: self.show_panes())
        # otro tamaño de página: el EPUB de la vista previa se rehace con sus ilustraciones a la medida
        device = self.device_box = _combo(self.device_var, list(DEVICES), 7, changed=self.device_changed)
        device.setAccessibleName("Aparato de la vista previa")
        # «Vistas en oscuro», no «Modo oscuro»: el tema oscuro de la ventana es otra cosa (Opciones → Apariencia)
        dark = qtk.Var.check(self.dark_var, QCheckBox("Vistas en oscuro"))
        dark.setToolTip("Las vistas previas con fondo oscuro, como el modo noche de los lectores")
        dark.toggled.connect(lambda _: self.book and self.redraw())
        self.dark_var.listeners.append(self.sync_dark_views)  # el panel «Original» del editor sigue este ajuste
        self.views_head = QWidget()  # se oculta con «Editar datos», que ocupa el sitio de las vistas
        self.views_head.setLayout(_row(self.tabs, 1, device, dark, _button("Editar texto…", self.edit_text),
                                       margins=(0, 0, 0, 0)))
        views.addWidget(self.views_head)
        self.pages = qtk.Box()
        panes = QHBoxLayout(self.pages)
        panes.setContentsMargins(0, 0, 0, 0)
        panes.setSpacing(theme.SPACE["pad"])
        self.pdf_pane, self.pdf_caption, self.pdf_view = self.preview_pane("PDF", self.pdf_step)
        self.epub_pane, self.epub_caption, self.epub_view = self.preview_pane("EPUB", self.epub_step)
        self.word_pane, self.word_caption, self.word_view = self.preview_pane("PDF de salida", self.word_step)
        self.word_pane.hide()
        from lnc.editor import webview  # aquí y no arriba: los procesos de trabajo no cargan Chromium
        if webview.available():
            # Oculta y vacía: con ella, la ventana nace preparada para Chromium y Chromium ya está en marcha. Sin
            # ella, abrir «Editar texto…» la volvía a crear y parecía que se cerraba y se abría otra aplicación
            self.chromium = webview.EpubView()
            self.chromium.hide()
            self.epub_pane.layout().addWidget(self.chromium)
        panes.addWidget(self.pdf_pane, 1)
        panes.addWidget(self.epub_pane, 1)
        panes.addWidget(self.word_pane, 1)
        views.addWidget(self.pages, 1)
        self.strip = qtk.Strip(THUMB_HEIGHT)
        self.strip.clicked.connect(self.jump)
        self.strip_on = True  # ¿se ve en este espacio de trabajo?
        views.addWidget(self.strip)
        views.addWidget(self.data_panel, 1)
        # Mientras se analiza, lista, hojas y tira muestran su esqueleto: se ve que algo está cargando
        self.loading = False
        self.shimmers = (qtk.Shimmer(self.tree.viewport(), _skeleton_rows(self.tree)),
                         qtk.Shimmer(self.pdf_view, _skeleton_page(self.pdf_view)),
                         qtk.Shimmer(self.epub_view, _skeleton_page(self.epub_view)),
                         qtk.Shimmer(self.strip.viewport(), _skeleton_strip))

        # Barra inferior: opciones del EPUB, estado, avisos y la acción principal
        bottom = QFrame(objectName="bottomBar")
        rows = QVBoxLayout(bottom)
        rows.setContentsMargins(10, 6, 10, 6)
        rows.setSpacing(4)
        self.quality_btn = _button("Calidad…", self.quality)
        self.quality_btn.setEnabled(False)
        self.gen_btn = _button("Generar EPUB…", self.generate, "primary")
        self.pdf_menu = QMenu(root)
        self.pdf_menu.aboutToShow.connect(self.fill_pdf_menu)  # el tamaño preferido puede cambiar en Opciones
        self.fill_pdf_menu()
        self.pdf_btn = _menu_button("PDF", self.pdf_menu)
        self.pdf_btn.setToolTip("El libro maquetado en PDF, con las mismas opciones que el EPUB")
        self.gen_btn.setEnabled(False)
        self.pdf_btn.setEnabled(False)
        self.options_row = QWidget()  # perfil, aspecto y «Generar»: solo con un libro abierto (update_chrome)
        rows.addWidget(self.options_row)
        # Aquí lo que se cambia mirando la vista previa: el lector de destino y el aspecto. El resto, en
        # Herramientas → Opciones
        self.font_last = "Del lector"  # a la que se vuelve si «Otra…» no elige archivo
        self.font_box = _combo(self.font_var, FONT_CHOICES, 8, changed=self.font_changed)
        # «Original» solo con un EPUB de entrada (show_book la pone o la quita): su CSS, sin tocar
        self.style_box = _combo(self.style_var, list(convert.STYLES), 10, changed=self.update_preview)
        self.style_box.setToolTip("«Original»: el aspecto del EPUB abierto, con su CSS y sus fuentes")
        # «Otro…»: el texto que se escriba es el separador, tal cual
        self.separator_box = _combo(self.separator_var, convert.SEPARATOR_CHOICES, 12, changed=self.separator_changed,
                                    other=lambda now: _ask_line(root, "Separador", "Separador de escena (se pone tal "
                                                                "cual entre las escenas):", now))
        self.separator_box.setToolTip("Elige uno, u «Otro…» para escribir el tuyo. «Icono propio»: una imagen tuya "
                                      "(PNG o JPG) hecha icono del color del texto")
        index = qtk.Var.check(self.contents_var, QCheckBox("Índice"))
        index.setToolTip("Página «Contenido» tras la portada, con los capítulos y sus subtítulos")
        self.toc_btn = _button("Configurar…", self.configure_toc, "link")
        self.toc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toc_btn.setToolTip("Configurar el índice de contenido (diseño, subtítulos, minutos, páginas…)")
        self.options_row.setLayout(_row(_label("Perfil:"), _combo(self.profile_var, list(PROFILES), 15,
                                                                 changed=self.apply_profile),
                            _label("Estilo:"), self.style_box,
                            _label("Separador:"), self.separator_box,
                            _label("Letra:"), self.font_box, index, self.toc_btn, 1, self.pdf_btn, self.gen_btn,
                                    spacing=5))  # con 6, la ventana pedía 1098 px y no cabía en 1093 (125 %)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(160)
        self.status = StatusLabel(objectName="muted")
        # Un estado largo se recorta en vez de ensanchar la ventana más allá de la pantalla
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.cancel_btn = _button("Cancelar", self.cancel_work)  # solo con un trabajo en curso (update_chrome)
        self.cancel_btn.setToolTip("Detiene el trabajo en curso; lo que estaba a medio escribir se borra")
        status_row = _row(self.progress, self.cancel_btn, self.status, self.quality_btn)
        status_row.setStretchFactor(self.status, 1)  # con un hueco elástico al lado, Ignored se quedaba en 0 px
        rows.addLayout(status_row)
        outer.addWidget(bottom)
        self.bottom = bottom

        self.tree.pressed.connect(self.on_click)
        self.tree.double_clicked.connect(self.on_double_click)
        self.tree.released.connect(self.on_drop)
        self.tree.selected.connect(self.update_preview)
        self.tree.verticalScrollBar().valueChanged.connect(lambda _: self.on_scroll())
        for key, kind in KEYS.items():
            self.tree.bind_key(getattr(Qt.Key, f"Key_{key.upper()}"), lambda kind=kind: self.shortcut(kind))
        self.tree.bind_key(Qt.Key.Key_F2, lambda: self.tree.selection() and self.edit_title(self.tree.selection()[0]))
        self.tree.bind_key(Qt.Key.Key_Up, lambda: self.move_selected(-1), Qt.KeyboardModifier.AltModifier)
        self.tree.bind_key(Qt.Key.Key_Down, lambda: self.move_selected(1), Qt.KeyboardModifier.AltModifier)
        self.tree.bind_key(Qt.Key.Key_E, self.edit_text)
        self.tree.bind_key(Qt.Key.Key_R, self.toggle_reviewed)
        self.find_entry.returnPressed.connect(self.search_book)
        self.find_results.currentRowChanged.connect(self.pick_found)
        QShortcut(QKeySequence("Escape"), self.find_bar, self.close_find,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        base = self.tree.font()
        self.fonts = {name: QFont(base) for name in KIND_COLOR}
        self.fonts["dropped"].setItalic(True)
        self.fonts["chapter"].setBold(True)
        self.fonts["subtitle"].setItalic(True)
        self.fonts["cut"].setStrikeOut(True)
        self.fonts["separator"].setItalic(True)
        # Marcos de tamaño fijo: solo cambian si cambia el sitio de las vistas previas, no con cada página
        self.idle_text, self.views_size = "Abre un PDF para ver la vista previa", None
        self.pages.resized.connect(self.on_resize)
        # Valores de fábrica: lo que no esté en «Libros nuevos» (o esté mal escrito) sale de aquí
        self.factory = {key: var.get() for key, var in self.fields().items() if key in options.BOOK_KEYS}
        self.load_settings()
        self.desk.start(page)
        self.update_chrome()
        self.apply_theme()
        # La señal es de la QApplication y sobrevive a la ventana: cerrada, ya no repinta widgets borrados
        theme.follow(qtk.app(), lambda: self.closed or self.apply_theme())
        self.poller = QTimer()
        self.poller.timeout.connect(self.poll)
        self.poller.start(100)
        qtk.after(2000, self.warm_worker)  # tras abrirse la ventana: arrancarlo no le quita el sitio
        # Carpeta vigilada de la sesión anterior: lo llegado con la ventana cerrada también se convierte
        self.watch, self.watch_sizes, self.watch_skip = "", {}, set()
        watch = self.settings.get("watch")
        if isinstance(watch, str) and watch and Path(watch).is_dir():  # Path("") sería la carpeta actual
            self.watch = watch
        self.watcher = QTimer()
        self.watcher.timeout.connect(self.poll_watch)
        self.watcher.start(WATCH_MS)

    def apply_theme(self):
        """Pone el tema elegido y vuelve a pintar lo que tiene colores propios (lista, vistas previas y diálogos)."""
        self.look = self.wanted_look()
        self.dark = theme.apply(qtk.app(), self.theme_var.get(), self.settings.get("accent", "Azul"),
                                theme.UI_SIZES.get(self.settings.get("ui_font"), 9))
        if self.spare_editor is not None and not self.spare_editor.can_reuse():
            self.discard_spare_editor()
        colors = theme.kind_colors(self.dark)
        for tag in colors:
            self.tree.tag_configure(tag, font=self.fonts[tag], foreground=colors[tag])
        self.mark_hidden(recolor=True)
        self.refresh_break_icons()
        self.update_quality()
        self.redraw()
        self.find_results.viewport().update()
        if self.text_editor:
            self.text_editor.recolor(self.dark)
        for name in ("quality_window", "spelling_window", "translate_window", "versions_window"):
            win = getattr(self, name, None)
            if win and shiboken6.isValid(win) and hasattr(win, "recolor"):
                win.recolor(self.dark)
        pal = getattr(self.root, "_palette_window", None)
        if pal and shiboken6.isValid(pal) and hasattr(pal, "recolor"):
            pal.recolor(self.dark)
        if self.book is None:  # las tarjetas de recientes llevan colores del tema
            self.fill_recent()
        self.data_btn.setIcon(_fold_icon(self.dark, not self.data_panel.isHidden()))
        # Igualar el alto de los botones vecinos usando el mayor (nunca encoger un QToolButton#menu bajo su texto)
        bar_h = max(btn.sizeHint().height() for btn in (self.open_btn, self.batch_btn, self.recent_btn, self.tools_btn))
        if bar_h > 0:
            for btn in (self.home_btn, self.open_btn, self.batch_btn, self.recent_btn, self.tools_btn, self.help_btn,
                        self.titles_btn):
                btn.setFixedHeight(bar_h)
        gen_h = max(self.gen_btn.sizeHint().height(), self.pdf_btn.sizeHint().height())
        if gen_h > 0:
            for btn in (self.gen_btn, self.pdf_btn):
                btn.setFixedHeight(gen_h)

    def sync_dark_views(self):
        """Sincroniza el panel «Original» del editor abierto con la casilla «Vistas en oscuro» de la ventana."""
        if self.text_editor:
            self.text_editor.sync_side_dark(self.dark_var.get())

    def show_panes(self):
        view = self.shown_view()
        self.pdf_pane.setVisible(view in (PDF, BOTH, THREE))
        self.epub_pane.setVisible(view in (EPUB, BOTH, THREE))
        self.word_pane.setVisible(view in (WORD, THREE))
        self.views_size = None
        self.redraw()

    def update_chrome(self):
        """Sin libro abierto, solo lo que sirve para empezar: Herramientas, Opciones y la pantalla de inicio (Abrir y
        Convertir ya están en el centro). Las opciones del EPUB, Generar, Calidad, Buscar y Recientes llegan con el
        libro; la barra de progreso y Cancelar solo salen mientras hay un trabajo en curso que no enseña otra ventana."""
        has, busy = self.book is not None, self.done is not None and self.work_bar is None
        self.root.setProperty("has_book", has)
        for widget in (self.open_btn, self.batch_btn, self.options_row, self.quality_btn, self.recent_btn, self.find_btn):
            widget.setVisible(has)
        # «Opciones…» siempre en el mismo sitio, con libro o sin él: desaparecía al abrir uno y en su sitio salía «Buscar»
        self.bottom.setVisible(has or busy)
        self.progress.setVisible(busy)
        self.cancel_btn.setVisible(busy)
        loading = not has and busy and self.stack.currentIndex() == 1  # analizando un libro
        if loading != self.loading:
            self.loading = loading
            self.idle_text = "" if loading else "Abre un PDF para ver la vista previa"  # sin aviso bajo las barras
            self.redraw()
            colors = theme.colors(self.dark)
            for shimmer in self.shimmers:
                shimmer.start(colors["line"], colors["shine"]) if loading else shimmer.stop()
        for action in self.book_actions:  # ocultas: en gris, en el tema oscuro parecían activas
            action.setVisible(has)
        self.desk.apply_level()
        self.desk.fill_quick()

    def on_error(self, kind, value, tb):
        """Fallo dentro de la ventana (un botón, un atajo): se apunta en errores.log y se avisa, en vez
        de perderse en una consola que el .exe no tiene."""
        path = sidefiles.log_error("".join(traceback.format_exception(kind, value, tb)), tb)
        messagebox.showerror("Algo falló", f"{value or kind.__name__}\n\nEl detalle queda en:\n{path}")

    def close(self):
        """Al cerrar a mitad de un trabajo, detiene el proceso y borra el EPUB a medio escribir.
        False si se canceló (editor de texto con cambios)."""
        editor = self.text_editor
        if editor:
            editor.sync_web()
        if editor and editor.dirty() and not messagebox.askyesno(
                "Cerrar", "El texto que estás editando tiene cambios sin guardar. ¿Cerrar y descartarlos?",
                parent=editor.win):
            editor.win.raise_()
            return False
        alone = not self.company()
        from lnc.ventana import catalog, recipes
        if alone and recipes.busy() and not messagebox.askyesno(
                "Cerrar", "La cola de recetas está trabajando: si sales ahora se corta y sigue la próxima vez que la pongas en marcha. "
                          "¿Salir igual?"):
            return False
        if (self.translations_running() or alone and translation.queues_running() and not recipes.busy()) and not messagebox.askyesno(
                "Cerrar", "Hay una traducción en curso: si sales ahora se corta lo que está en camino, aunque quizá se cobre "
                          "(lo anterior ya está guardado y se puede continuar otro día). ¿Salir igual?"):
            return False
        for win in self.translate_windows():
            win.ui.keep()  # lo que se está escribiendo no se ha guardado: se hace al cambiar de párrafo
            if win.ui.book.trouble and not win.ui.book.retry() and not messagebox.askyesno(
                    "Cerrar", f"No se pudo guardar la traducción: {win.ui.book.trouble}.\n\n¿Cerrar igual? Se pierde lo que falta "
                              "por guardar."):
                return False
        if not self.save_review() and not messagebox.askyesno(
                "Cerrar", f"{self.status.text()}.\n\n¿Cerrar igual? Se pierde lo revisado desde la última vez que se "
                          "guardó."):
            return False
        if editor:
            editor.reuse_key = None
            editor.win.done(0)
            self.save_review()  # con dónde quedó el editor (editor_at)
        if alone:
            recipes.close()
            catalog.stop()
            translation.close_all()  # la copia junto al libro, al día
        else:
            self.end_translations()
        if self.recording:
            self.recording.cancel()  # lo grabado se queda y sigue otro día
        self.leave_backup()
        self.anchor_cache.clear()  # ya guardado: suelta la copia del libro y sus ilustraciones
        self.discard_spare_editor()
        self.poller.stop()
        self.watcher.stop()
        if self.lang_timer:  # el informe se recalcularía sobre la ventana ya cerrada
            qtk.cancel(self.lang_timer)
        if self.autosave_timer:  # ya se guardó arriba
            qtk.cancel(self.autosave_timer)
        self.desk.remember()
        self.save_settings()
        if self.done:
            self.stop_work()
        if self.standby and self.standby[0].is_alive():
            self.standby[0].terminate()
        if self.lt_server and alone:  # Java con ~1 GB: no se queda tras la ventana
            grammar.stop(self.lt_server[0])
        self.thumb_job += 1  # cancela las miniaturas pendientes
        if self.pdf_doc:
            self.pdf_doc.close()
            self.pdf_doc = None
        if self.preview_doc:
            self.preview_doc[1].close()
        self.stop_word()
        Path(self.preview_path).unlink(missing_ok=True)
        self.lock_book(None)
        self.root.on_close, self.closed = None, True
        freezes = getattr(_log_start, "freezes", None)
        LOG.info("Se cierra la ventana · memoria máx. %s MB · %s congelaciones (la peor, %.1f s)",
                 registro.peak_memory_mb(), freezes.count if freezes else 0, freezes.worst if freezes else 0)
        self.root.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)  # libera la ventana y sus diálogos
        self.root.close()
        return True

    def close_tools(self, names):
        """Cierra las ventanas de herramientas abiertas (atributos names; algunas guardan (ventana, …))."""
        for win in (getattr(self, name, None) for name in names):
            win = win[0] if isinstance(win, tuple) else win
            if win and shiboken6.isValid(win):
                win.close()

    def raise_tool(self, name):
        """True si la herramienta name ya está abierta: se trae al frente. Un doble clic abría dos y al abrir otro
        libro solo se cerraba la última; la otra cambiaba el libro nuevo con datos del anterior."""
        win = getattr(self, name, None)
        win = win[0] if isinstance(win, tuple) else win
        if win and shiboken6.isValid(win) and self.desk.raise_docked(win):
            return True
        if win and shiboken6.isValid(win) and win.isVisible():
            win.raise_()
            win.activateWindow()
            return True
        return False

    def dialog(self, title, modal=False, parent=None):
        """Ventana secundaria con su columna; sin modal, la principal sigue usable (como Toplevel). parent: otra
        ventana encima de la que debe salir (el editor, que es modal)."""
        win = Dialog(parent or self.root)
        win.setWindowTitle(title)
        win.setModal(modal)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        m = theme.SPACE["section"]
        column.setContentsMargins(m, m, m, m)
        column.setSpacing(theme.SPACE["pad"])
        if not modal and parent is None:
            self.desk.offer(win)
        return win, column

    def show_late(self, win, name):
        """Muestra win, el resultado de un trabajo que tardó, sin quitar el foco a la herramienta que se abrió
        mientras tanto: Ortografía salía encima de «Página de personajes» y se llevaba lo que se escribía."""
        busy = QApplication.activeWindow()
        win.show()
        if busy is not None and busy is not self.root.window() and busy is not win and busy.isVisible():
            busy.raise_()
            busy.activateWindow()
            self.status.setText(f"{name} lista: está detrás de «{busy.windowTitle()}»")
