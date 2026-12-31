"""Construcción y edición de la ventana «Traducir»."""
import types
from pathlib import Path

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QGridLayout, QLabel, QLineEdit, QMenu, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QVBoxLayout, QWidget)

from lnc.editor import editor
from lnc.motor import convert, translate
from lnc.motor.translate import profile_name
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion import translation as session
from lnc.sesion.translation.exchange import DAMAGED
from lnc.util.system import disk_reason

from .deferred import bind_deferred
from .glossary_view import show_glossary
from .history_view import show_history
from .jobs import bind_jobs
from .plan_view import show_plan
from .rows import bind_rows
from .spanish import bind_spanish
from .storage import series_memory
from .views import _Cards, bind_views


def show(owner):
    """Traducción automática con revisión lado a lado, como Ebook Translator de Calibre: cada párrafo con su
    traducción, que se corrige a mano o se pide otra vez; «Aplicar al libro» los cambia de una vez. Lo traducido
    se guarda tras cada lote: se puede cerrar y seguir otro día sin pagar dos veces lo mismo. Aquí se monta la ventana; lo
    que hace cada parte está en rows, jobs, spanish y views, que comparten ui."""
    if not (owner.book and owner.pdf):
        return None
    old = getattr(owner, "translate_window", None)
    # Oculta pero terminando su lote (se cerró a mitad): vuelve la misma, si es de este libro
    if (old and shiboken6.isValid(old) and old.parts["book"] is owner.book
            and (old.isVisible() or old.parts["work"]["thread"])):
        old.parts["work"]["closing"] = False
        old.show()
        old.raise_()
        old.activateWindow()
        return old
    pdf = owner.pdf  # la ventana guarda siempre en su libro, aunque mientras tanto se abra otro
    if not isinstance(owner.settings.get("translate"), dict):
        owner.settings["translate"] = {}
    prefs = owner.settings["translate"]  # el mismo dict que edita Opciones → Traducción
    try:
        book = session.open_book(pdf, bool(prefs.get("classic")))
    except OSError as e:  # sin abrirla: lo que se guardara borraría lo que hay en el archivo
        messagebox.showerror("Traducir", f"No se pudo leer la traducción guardada: {disk_reason(e)}.\n\nPuede tenerla "
                             "abierta OneDrive u otro programa. Prueba otra vez en un momento.")
        return None
    except session.Busy:
        messagebox.showerror("Traducir", "Otra ventana de LightScriptor tiene abierta la traducción de este libro. Ciérrala allí y "
                                         "vuelve a intentarlo.")
        return None
    except (session.Newer, session.NewerFile):
        messagebox.showerror("Traducir", "La traducción de este libro la guardó una versión más nueva de LightScriptor. Actualiza la "
                                         "aplicación para abrirla: con esta se perdería parte.")
        return None
    view = session.View(book)
    done = view.done
    series = owner.series_var.get()
    memory = series_memory(pdf, series)  # lo ya traducido en los otros tomos de la serie
    sources = {v["source"]: k for k, v in memory.items() if v.get("source")}  # original -> su clave
    for name in ("models", "keys"):
        if not isinstance(prefs.get(name), dict):
            prefs[name] = {}
    win, column = owner.dialog("Traducir")
    owner.translate_window = win
    win.resize(1100, 760)
    src, dst, engine, scope = QComboBox(), QComboBox(), QComboBox(), QComboBox()
    for code, name in translate.LANGS.items():
        src.addItem(name, code)
        if code != "auto":
            dst.addItem(name, code)
    src.setCurrentIndex(max(0, src.findData(book.src if done else prefs.get("src", "auto"))))
    dst.setCurrentIndex(max(0, dst.findData(book.dst if done else prefs.get("dst", "es"))))
    engine.addItems(list(translate.ENGINES))
    engine.setCurrentIndex(max(0, engine.findText(str(prefs.get("engine", "")))))
    sections = owner.translation_sections()
    scope.addItem("Todo el libro", None)
    for n, (_, _, title) in enumerate(sections):
        scope.addItem(title, n)
    scope.setMinimumContentsLength(34)
    scope.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    model, base, api_key = QComboBox(), QLineEdit(), QLineEdit()
    # Se elige de los que da «Buscar modelos» u «Otro…» para escribirlo
    model.setMinimumContentsLength(22)
    model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    model.setPlaceholderText("Elige uno")
    qtk.ask_other(model, lambda now: qtk.ask_line(win, "Modelo", "Nombre del modelo:", now))
    models_btn = qtk.button("Buscar modelos", lambda: ui.find_models())
    api_key.setEchoMode(QLineEdit.EchoMode.Password)
    base.setPlaceholderText("http://localhost:11434/v1")
    base.setMinimumWidth(260)
    model_label, base_label, key_label = QLabel("Modelo:"), QLabel("URL:"), QLabel("Clave:")
    glossary_btn = qtk.button("Glosario y estilo…", lambda: ui.edit_glossary())
    plan_btn = qtk.button("Plan y presupuesto…", lambda: show_plan(ui))
    plan_btn.setToolTip("Qué ve la IA, cuántas peticiones salen, lo que cuesta y cuánto puede gastar como mucho")
    settings = QFrame()
    settings.setObjectName("card")
    inside = QVBoxLayout(settings)
    inside.setContentsMargins(12, 10, 12, 10)
    inside.setSpacing(8)
    # Motor, modelo y clave se eligen en Opciones → Traducción; aquí solo se ven en el resumen. Los controles
    # siguen, ocultos: de ellos leen traducir, revisar con la IA y el glosario
    summary = qtk.label("", "muted")
    engine_btn = qtk.button("Motor y claves…", lambda: owner.open_options("Traducción"))
    engine_box = QWidget()
    engine_box.setLayout(qtk.row(engine, model_label, model, models_btn, base_label, base, key_label, api_key))
    engine_box.hide()
    inside.addLayout(qtk.row(QLabel("De:"), src, QLabel("A:"), dst, summary, engine_btn, 1, QLabel("Alcance:"),
                          scope, glossary_btn, plan_btn))
    inside.addLayout(qtk.row(engine_box, 1))
    hint = qtk.label("", "muted")
    hint.setWordWrap(True)
    inside.addWidget(hint)
    column.addWidget(settings)
    # Filtros por estado con su cuenta y buscador: entre miles de párrafos se va directo a lo que falta
    chips, chip_group = {}, QButtonGroup(win)
    for key, label in (("all", "Todos"), ("Pendiente", "Pendientes"), ("Dudoso", "Dudosos"),
                       ("Con fallos", "Con fallos"), ("decide", "Por decidir"), ("warn", "Con avisos"),
                       ("sense", "Posibles cambios de sentido"),
                       ("De la serie", "De la serie"),
                       ("A mano", "A mano"), ("done", "Traducidos")):
        chip = QPushButton(label)
        chip.setObjectName("chip")
        chip.setCheckable(True)
        chip.clicked.connect(lambda _=False: (work.update(only=None), ui.show_rows()))
        chip_group.addButton(chip)
        chips[key] = chip
    chips["all"].setChecked(True)
    chips["decide"].setToolTip("Párrafos con otra traducción que mirar: llegó tarde, viene de otra copia o la frase se repite en "
                               "el libro traducida de otra forma")
    chips["sense"].setToolTip("Párrafos en los que la traducción puede negar, afirmar o dudar al revés que el original. Son indicios: una "
                              "traducción libre también los da. Al elegir uno se ve el motivo bajo la traducción. No se corrige ni "
                              "se vuelve a pedir nada")
    search = QLineEdit()
    search.setPlaceholderText("Buscar en original y traducción")
    search.setClearButtonEnabled(True)
    search.setMinimumWidth(220)
    search.textChanged.connect(lambda _: ui.show_rows())
    lang_filter = QComboBox()
    lang_filter.setMinimumContentsLength(20)
    lang_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    lang_filter.setToolTip("Solo los párrafos traducidos de un idioma a otro: para encontrar los que se tradujeron "
                           "a un idioma por error y volver a traducirlos")
    lang_filter.activated.connect(lambda _: ui.show_rows())
    inside.addLayout(qtk.row(search, 1, qtk.label("Idioma:"), lang_filter))
    column.addLayout(qtk.row(*chips.values(), 1))
    panes = QSplitter(Qt.Orientation.Vertical)
    column.addWidget(panes, 1)
    table = qtk.RowList(("orig", "trans", "state"), {"orig": "Original", "trans": "Traducción", "state": "Estado"},
                        {"state": 120}, stretch="orig")
    table.setHeaderHidden(True)
    table.setColumnHidden(1, True)  # la traducción va dentro de la tarjeta, bajo el original
    table.setItemDelegate(_Cards(table, lambda: (theme.colors(owner.dark), theme.state_colors(owner.dark))))
    table.setSelectionMode(table.SelectionMode.ExtendedSelection)  # varios con Ctrl o Mayús: «Retraducir selección»
    panes.addWidget(table)
    bottom = QWidget()
    lower = QGridLayout(bottom)
    lower.setContentsMargins(0, 8, 0, 0)
    lower.setHorizontalSpacing(10)
    for side in (0, 1):  # mitad y mitad: una corrección larga con sus botones no estrecha el original
        lower.setColumnStretch(side, 1)
        lower.setColumnMinimumWidth(side, 300)
    original_box, translation_box = QPlainTextEdit(), QPlainTextEdit()
    translation_box.setTabChangesFocus(True)  # aquí un tabulador no pinta nada, y sin ratón no se salía de la caja
    for pane in (original_box, translation_box):
        font = pane.font()
        font.setPointSizeF(10.5)
        pane.setFont(font)
    original_box.setReadOnly(True)
    original_box.setPlaceholderText("Elige un párrafo de la lista")
    translation_box.setPlaceholderText("La traducción: corrígela aquí, a mano")
    # Faltas subrayadas como en «Editar texto…», con destino español
    look = editor.Look(translation_box.document())
    look.set_tags(theme.editor_tags(owner.dark))
    translation_box.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    translation_box.customContextMenuRequested.connect(lambda pos: ui.spell_menu(pos))
    typing = QTimer(win)  # lo que se escribe se revisa al parar un momento
    typing.setSingleShot(True)
    typing.setInterval(800)
    typing.timeout.connect(lambda: ui.typed_words())
    translation_box.textChanged.connect(lambda: (typing.start(), ui.typed()))
    doubt = qtk.label("", "warn")
    doubt.setWordWrap(True)
    prev_btn = qtk.ArrowButton(-1, lambda: ui.step(-1), "Párrafo anterior")
    next_btn = qtk.ArrowButton(1, lambda: ui.step(1), "Párrafo siguiente")
    orig_lbl, trans_lbl = qtk.label("Original", "muted"), qtk.label("Traducción (se corrige aquí)", "muted")
    for lbl in (orig_lbl, trans_lbl):
        f = QFont(lbl.font())
        f.setWeight(QFont.Weight.DemiBold)
        lbl.setFont(f)
    lower.addWidget(orig_lbl, 0, 0)
    lower.addWidget(trans_lbl, 0, 1)
    lower.addWidget(original_box, 1, 0)
    # La corrección que propone la IA revisora, bajo la traducción: en su caja, una larga se lee entera
    fix_box = QPlainTextEdit()
    fix_box.setReadOnly(True)
    fix_box.setFont(translation_box.font())
    fix_box.setMaximumHeight(84)
    fix_box.setToolTip("Corrección que propone la IA: «Aceptar corrección» la pone como traducción")
    fix_box.hide()
    right = QVBoxLayout()
    right.setSpacing(6)
    right.addWidget(translation_box, 1)
    right.addWidget(fix_box)
    lower.addLayout(right, 1, 1)
    # Lo que propone la IA revisora para el párrafo elegido: se acepta o se da por bueno lo que hay
    accept_btn = qtk.button("Aceptar corrección", lambda: ui.settle(True), "accent")
    discard_btn = qtk.button("Descartar", lambda: ui.settle(False))
    discard_btn.setToolTip("La traducción se queda como está y cuenta como revisada")
    accept_all_btn = qtk.button("Aceptar todas", lambda: ui.settle_all())
    accept_all_btn.setToolTip("Pone la corrección de la IA en todos los párrafos «Con fallos» de una vez")
    accept_btn.hide()
    discard_btn.hide()
    accept_all_btn.hide()
    same_btn = qtk.button("", lambda: ui.spread_same())
    same_btn.setToolTip("Esta frase sale más veces en el libro con otra traducción o sin ella")
    others_btn = qtk.button("", lambda: ui.others_menu().exec(others_btn.mapToGlobal(others_btn.rect().bottomLeft())))
    others_btn.setToolTip("Las traducciones que tuvo este párrafo, para volver a una")
    same_btn.hide()
    others_btn.hide()
    lower.addLayout(qtk.row(prev_btn, next_btn, 1, same_btn, others_btn), 2, 0)
    fixes = qtk.row(doubt, accept_btn, accept_all_btn, discard_btn)
    fixes.setStretch(0, 1)
    lower.addLayout(fixes, 2, 1)
    win.recolor = lambda dark: (look.set_tags(theme.editor_tags(dark)), table.viewport().update())
    # Un párrafo pendiente que se parece a uno ya traducido en otro tomo de la serie
    similar_label, similar_btn = qtk.label("", "muted"), qtk.button("Usar esta", lambda: ui.use_similar())
    similar_label.setWordWrap(True)
    similar_row = QWidget()
    similar_row.setLayout(qtk.row(similar_label, similar_btn))
    similar_row.layout().setStretch(0, 1)
    similar_row.hide()
    lower.addWidget(similar_row, 3, 0, 1, 2)
    panes.addWidget(bottom)
    panes.setSizes([470, 200])
    panes.setStretchFactor(0, 3)  # al encoger la ventana (zoom de Windows), la lista conserva más alto
    qtk.lock(panes)  # las listas tienen su tamaño
    progress = QProgressBar()
    progress.setTextVisible(False)
    progress.hide()
    column.addWidget(progress)
    # Lo que no se pudo guardar, o una traducción que se puede recuperar: se queda hasta que se arregla
    notice = qtk.label("", "warn")
    notice.setWordWrap(True)
    notice_btn, copy_btn = qtk.button("", lambda: work["remedy"]()), qtk.button("Guardar copia en…", lambda: save_copy())
    notices = qtk.row(notice, notice_btn, copy_btn)
    notices.setStretch(0, 1)
    column.addLayout(notices)
    status = qtk.StatusLabel()
    column.addWidget(status)
    run_btn = qtk.button("Traducir", lambda: ui.run(), "primary")  # abajo a la derecha, junto a «Cerrar» (guía)
    again_btn = qtk.button("Retraducir selección", lambda: ui.run(again=True))
    apply_btn = qtk.button("Aplicar al libro", lambda: ui.apply())
    coherence_btn = qtk.button("Coherencia…", lambda: ui.coherence())
    coherence_btn.setToolTip("Nombres y términos del original que la traducción escribe de varias formas")
    review_btn = qtk.button("Revisar con IA", lambda: ui.review())
    review_btn.setToolTip("La IA compara cada traducción con su original y marca las que cambian el sentido, se "
                          "dejan algo o no suenan naturales, con una corrección. Revisa los párrafos elegidos "
                          "(dos o más) o, si no, todo lo traducido que aún no miró.")
    cancel_btn = qtk.button("Cancelar", lambda: ui.cancel())
    cancel_btn.setToolTip("Corta también lo que está en camino, aunque quizá se cobre. Lo guardado se queda")
    resume_btn = qtk.button("Continuar", lambda: ui.resume_last())
    more = QMenu(win)
    more.addAction("Historial de trabajos…", lambda: show_history(ui))
    more.addAction("Guardar una copia de la traducción…", lambda: save_copy())
    more.addAction("Recuperar de una copia…", lambda: load_copy())
    more_btn = qtk.menu_button("Más", more)
    for widget in (cancel_btn, resume_btn, notice, notice_btn, copy_btn):
        widget.hide()
    column.addLayout(qtk.row(again_btn, review_btn, coherence_btn, more_btn, 1, apply_btn, cancel_btn, resume_btn, run_btn,
                          qtk.button("Cerrar", lambda: close())))
    for widget, name in ((table, "Párrafos del libro"), (original_box, "Original"), (translation_box, "Traducción, editable"),
                         (fix_box, "Corrección que propone la IA"), (doubt, "Avisos de este párrafo"), (notice, "Aviso"),
                         (status, "Estado"), (progress, "Progreso"), (scope, "Alcance"), (src, "Idioma de origen"),
                         (dst, "Idioma de destino"), (lang_filter, "Filtro de idioma"), (search, "Buscar")):
        widget.setAccessibleName(name)
    # only: ids que se dejan a la vista (los de «Coherencia…»), hasta que se pulsa un filtro. loaded: lo que se puso en el
    # cuadro de la traducción: si dice otra cosa, se escribió a mano
    work = {"thread": None, "shown": None, "loaded": "", "edited": None, "engine": "", "count": 0, "total": 0, "closing": False,
            "only": None, "check": 0, "guess": 0, "quality": {}, "series": translate.SeriesTerms(), "blocks": None, "line": "",
            "failed": {}, "estimate": None, "remedy": None}
    warnings = {}  # id -> avisos de español de su traducción (informe de calidad y ortografía)
    # Proceso de ortografía (arranca con la primera traducción al español), lo que ya dijo y lo que se le pidió
    spell = {"proc": None, "unknown": set(), "checked": set(), "suggestions": {}, "words": {}}
    rows = {}  # fila (índice del bloque) -> (id de su aparición, prefijo, texto original)
    index = {}  # id -> sus filas: un lote no recorre la lista entera (miles de párrafos)
    ui = types.SimpleNamespace(
        win=win, owner=owner, pdf=pdf, series=series, book=book, view=view, done=done, work=work, prefs=prefs, rows=rows, index=index,
        places={}, twins={}, sections=sections, memory=memory, sources=sources, warnings=warnings, spell=spell, look=look, typing=typing,
        src=src, dst=dst, engine=engine, model=model, base=base, api_key=api_key, scope=scope, chips=chips, search=search,
        lang_filter=lang_filter, table=table, original_box=original_box, translation_box=translation_box, doubt=doubt, fix_box=fix_box,
        accept_btn=accept_btn, discard_btn=discard_btn, accept_all_btn=accept_all_btn, same_btn=same_btn, others_btn=others_btn,
        similar_label=similar_label, similar_row=similar_row, progress=progress, status=status, run_btn=run_btn, apply_btn=apply_btn,
        cancel_btn=cancel_btn, resume_btn=resume_btn, models_btn=models_btn, notice_btn=notice_btn,
        idle_only=(again_btn, src, dst, engine, scope, model, models_btn, base, api_key, glossary_btn, coherence_btn, review_btn))
    again = " Un párrafo sin los términos del glosario se pide otra vez con ellos"
    hints = {"google": "Gratis y sin cuenta, frase a frase: los diálogos salen más literales. Si Google corta por "
                       "exceso de peticiones, la traducción espera y lo vuelve a intentar." + again + ".",
             "gcloud": "La API oficial de Google: no corta por exceso de peticiones y trae 500.000 caracteres "
                       "gratis al mes; pide una clave de Google Cloud con la facturación activada."
                       + again + ", y gasta esos caracteres.",
             "deepl": "Más natural que Google, frase a frase. La clave gratuita (acaba en «:fx») trae 500.000 "
                      "caracteres al mes." + again + ", y gasta esos caracteres.",
             "openai": "La IA traduce varios capítulos a la vez viendo el capítulo entero, el glosario y la ficha de "
                       "personajes de «Glosario y estilo…», y repasa sola lo dudoso. Se paga por uso con tu clave.",
             "custom": "Modelo en tu equipo (Ollama, LM Studio): gratis y privado, lento sin una buena tarjeta "
                       "gráfica. Escribe la URL de su API y el nombre del modelo.",
             "cli": "Usa la sesión de la herramienta instalada. El proveedor recibe el texto y puede consumir cuota o saldo.",
             "configured": "OpenCode usa tus proveedores y conserva sesiones. El modelo elegido puede consumir saldo.",
             "opencode": "OpenCode 2 envía el texto a un proveedor externo que puede conservarlo. "
                         "Solo modelos gratuitos con cuota limitada. Elige uno en «Motor y claves…».",
             "gateway": "Pasarela en tu equipo que reparte el trabajo entre modelos gratis de varios proveedores. "
                        "Arráncala antes de traducir y pon la clave que te da. Con «auto» el modelo puede cambiar "
                        "entre lotes: para un libro entero, mejor elegir uno con «Buscar modelos»."}

    def remember():
        """Guarda en las preferencias lo escrito para el motor elegido; la clave, cifrada."""
        name = work["engine"]
        if name:
            prefs["models"][name] = model.currentText().strip()
            try:
                prefs["keys"][name] = translate.kept_key(prefs["keys"].get(name, ""), api_key.text().strip())
            except OSError:
                prefs["keys"].pop(name, None)  # sin cifrar no se guarda: se vuelve a pedir
            if translate.ENGINES[name].get("custom"):
                prefs["base"] = base.text().strip()
        prefs.update(engine=engine.currentText(), src=src.currentData(), dst=dst.currentData())
        book.languages(src.currentData(), dst.currentData())
        owner.settings["translate"] = prefs
        owner.save_settings()

    def ask_series():
        """Lo que los otros tomos de la serie saben de los términos y personajes que salen en este."""
        whole = "\n".join(t for _, _, t in translate.units(owner.book, 0, len(owner.book.blocks)))
        work["series"] = owner.series_terms(whole, dst.currentData())

    def merge(arrived):
        """Pone traducciones de fuera ({id: texto}), salvo donde ya hay algo escrito a mano."""
        ui.keep()
        ui.put({k: {"text": text, "hand": False, "src": src.currentData(), "dst": dst.currentData(),
                    "source": ui.places[k].text if k in ui.places else ""}
                for k, text in arrived.items() if not done.get(k, {}).get("hand")})

    def show_hint():
        """Qué da el motor elegido y lo que además recibe de la serie: las notas de personajes, solo una IA."""
        info, known = translate.ENGINES[engine.currentText()], work["series"]
        text = hints["cli" if info.get("cli") else "configured" if info.get("configured") else "opencode" if info["kind"] == "opencode"
                     else "custom" if info.get("custom") else "gateway" if info.get("gateway")
                     else "openai" if "model" in info else info["kind"]]
        ai = info["kind"] in translate.AI
        lent = [convert.counted(len(found), one) for found, one in (
            (known.new_pairs(owner.tr_glossary), "término"), (ai and known.new_people(owner.tr_notes), "personaje"),
            (known.names if ai else known.kept, "nombre")) if found]
        if lent:
            whose = "otros tomos de la serie, hasta este" if known.numbered else "los demás tomos de la serie"
            text += f" De {whose}: {', '.join(lent)}."
        hint.setText(text)

    def show_engine():
        name = work["engine"] = engine.currentText()
        info = translate.ENGINES[name]
        # la lista buscada era de otro motor
        from ..model_catalog import catalog
        qtk.fill_choices(model, catalog(prefs, name).get("ids", []), prefs["models"].get(name) or info.get("model", ""))
        api_key.setText(translate.unprotect(prefs["keys"].get(name, "")))
        base.setText(prefs.get("base") or info.get("base", ""))
        api_key.setPlaceholderText("Opcional" if info.get("custom") else "Clave API")
        show_hint()
        missing = info.get("key") and not api_key.text().strip()
        summary.setText(f"Motor: {name}" + (f" · {model.currentText().strip()}" if "model" in info else "")
                        + (" · falta la clave" if missing else ""))
        plan_btn.setText("Plan y presupuesto…" if info["kind"] not in translate.AI
                         else f"Plan: {translate.PROFILES[profile_name(prefs)].title}…")

    def reload():
        """Tras «Opciones»: el motor y la clave de las preferencias, que acaban de cambiar."""
        if shiboken6.isValid(win):
            engine.setCurrentIndex(max(0, engine.findText(str(prefs.get("engine", "")))))
            show_engine()
            if not work["thread"]:
                ui.count()  # lo que costaría, con el motor nuevo

    # Guardar y recuperar
    def say_notice(text="", action="", remedy=None, copy=False):
        work["remedy"] = remedy
        notice.setText(text)
        notice_btn.setText(action)
        for widget, on in ((notice, text), (notice_btn, action), (copy_btn, copy)):
            widget.setVisible(bool(on))

    def show_trouble():
        """El aviso de lo que no se pudo guardar: no se va hasta que se guarda."""
        if book.trouble:
            say_notice(f"▲ No se pudo guardar la traducción: {book.trouble}. Lo que falta sigue en esta ventana: no la cierres sin "
                       "guardarlo.", "Guardar otra vez", retry_save, copy=True)
        elif book.copy_trouble:
            say_notice(f"La traducción está guardada en este equipo. Falta su copia junto al libro: {book.copy_trouble}.",
                       "Copiar otra vez", retry_save)
        elif work["remedy"] is retry_save:
            say_notice()

    def retry_save():
        """Guarda lo que quedó pendiente. Cierto si ya no falta nada."""
        done_now = book.retry()
        show_trouble()
        if done_now:
            status.setText("Guardado: no queda nada pendiente.")
        return not book.trouble

    def save_copy():
        ui.keep()
        chosen = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Traducción de LightScriptor", "*.json")],
                                              initialfile=f"{pdf.stem} - traducción.json", parent=win)
        if not chosen:
            return
        try:
            book.save_copy(chosen)
        except OSError as e:
            messagebox.showerror("Guardar copia", f"No se pudo guardar: {disk_reason(e)}", parent=win)
            return
        status.setText(f"Copia guardada en {chosen}")

    def load_copy():
        chosen = filedialog.askopenfilename(filetypes=[("Traducción de LightScriptor", "*.json")], parent=win)
        if chosen:
            bring_back(Path(chosen))

    def bring_back(source):
        """Junta lo de una copia o de otra base: rellena lo que falta y lo distinto queda en «Por decidir»."""
        ui.keep()
        try:
            many = book.bring_back(source)
        except (OSError, session.Busy, session.Newer, session.NewerFile, *DAMAGED) as e:
            messagebox.showerror("Recuperar", f"No se pudo leer esa copia: {getattr(e, 'strerror', '') or 'no es una traducción que '
                                 'esta versión entienda'}.", parent=win)
            return
        say_notice()
        show_trouble()
        ui.refresh(view.sync())
        ui.check()
        status.setText(f"Recuperados {convert.counted(many, 'párrafo')}. Los que aquí decían otra cosa siguen igual, con la otra "
                       "versión en «Por decidir».")

    def close():
        ui.keep()
        remember()
        if work["thread"]:  # a mitad de lote: lo que está en camino se espera, se guarda y se cierra (finish_close)
            work["thread"].pause()
            work["closing"] = True
            run_btn.setEnabled(False)
            run_btn.setText("Pausando…")
            status.setText("Terminando el lote en curso para guardarlo; luego se para.")
            win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)  # cerrar desde fuera solo la oculta
            win.hide()
            return
        if release():
            win.on_reject = None
            win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            win.close()

    def release():
        """Suelta la traducción del libro. Falso si algo no se pudo guardar y se prefiere no cerrar."""
        if not book.close(view):
            show_trouble()
            if not messagebox.askyesno("Traducir", f"No se pudo guardar la traducción: {book.trouble}.\n\nSi cierras ahora se pierde "
                                                   "lo que falta por guardar. ¿Cerrar igual?", parent=win):
                return False
            book.close(view, force=True)
        ui.stop_spell()
        for timer in (typing, news):
            timer.stop()
        return True

    def finish_close():
        """Acabó lo que estaba en camino con la ventana ya cerrada. Falso si hay que volver a enseñarla."""
        if book.trouble and not book.retry():
            work["closing"] = False
            win.show()  # oculta, nadie vería que falta algo por guardar
            show_trouble()
            return False
        book.close(view)
        ui.stop_spell()
        win.deleteLater()
        return True

    def look_for_news():
        """Lo que cambió en otra ventana del mismo libro o al juntar el archivo con otra copia."""
        if view.news and not work["thread"]:
            ui.keep()
            ui.refresh(view.sync())
            show_trouble()

    for fn in (remember, say_notice, show_trouble, retry_save, finish_close, show_hint, show_engine):
        setattr(ui, fn.__name__, fn)
    bind_spanish(ui)
    bind_rows(ui)
    bind_jobs(ui)
    bind_deferred(ui)
    bind_views(ui)
    ui.edit_glossary = lambda: show_glossary(ui)
    news = QTimer(win)
    news.timeout.connect(look_for_news)
    news.start(1000)
    win.on_reject = close
    table.selected.connect(ui.pick)
    engine.activated.connect(lambda _: (remember(), show_engine(), ui.count()))
    scope.activated.connect(lambda _: ui.fill())
    src.activated.connect(lambda _: ui.count())
    dst.activated.connect(lambda _: (ask_series(), show_hint(), ui.fill()))  # con lo de la serie que esté en ese idioma
    ask_series()
    show_engine()
    ui.fill()
    win.ui = ui
    win.parts = {"summary": summary, "engine_btn": engine_btn, "reload": reload, "hint": hint, "show_hint": show_hint,
                 "table": table, "run": ui.run, "apply": ui.apply, "translation": translation_box, "engine": engine,
                 "scope": scope, "dst": dst, "src": src, "key": api_key, "status": status, "work": work, "done": done,
                 "glossary": ui.edit_glossary, "close": close, "merge": merge, "pdf": pdf, "book": owner.book,
                 "model": model, "models": ui.find_models, "chips": chips, "search": search, "step": ui.step,
                 "doubt": doubt, "progress": progress, "langs": lang_filter, "coherence": ui.coherence,
                 "warnings": warnings, "check": ui.check, "look": look, "spell": spell, "add_word": ui.add_word,
                 "similar": similar_label, "similar_row": similar_row, "use_similar": ui.use_similar,
                 "review": ui.review, "accept": lambda: ui.settle(True), "discard": lambda: ui.settle(False),
                 "accept_btn": accept_btn, "fix": fix_box, "accept_all": ui.settle_all, "accept_all_btn": accept_all_btn,
                 "alternatives": ui.alternatives, "notice": notice, "retry_save": retry_save, "resume": ui.resume_last,
                 "resume_btn": resume_btn, "cancel": ui.cancel}
    qtk.watch(win, ui.renew)
    ui.offer_resume()
    ui.offer_remote()
    show_trouble()
    lost = book.older() if not (done or work["remedy"]) else ()  # un aviso a la vez: este vuelve al abrir otro día
    if lost:
        say_notice(f"Hay una traducción de este libro con {convert.counted(len(lost[0]['ids']), 'párrafo')} que ya no está junto a él: "
                   "su archivo se borró o se cambió.", "Recuperarla", lambda: bring_back(lost[0]["id"]))
    said = [*book.notices, *([f"La traducción guardada estaba dañada: copia en {book.backup}"] if book.backup else [])]
    if said:
        status.setText(" ".join(said))
    win.show()
    return win
