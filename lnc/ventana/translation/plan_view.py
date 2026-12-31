"""«Plan y presupuesto…»: qué ve la IA, qué peticiones saldrían, a dónde va el texto y cuánto puede gastar como mucho. Lo que se
enseña es el mismo plan que después se ejecuta."""
import collections
import queue
import threading
from urllib.parse import urlsplit

import shiboken6
from PySide6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLineEdit, QSpinBox, QVBoxLayout

from lnc.motor import convert, translate
from lnc.motor.translate.capabilities import GATEWAYS, known
from lnc.motor.translate.remote import available as deferrable
from lnc.qt import qtk
from lnc.sesion import translation as session
from lnc.util import sidefiles

from .deferred import TERMS

SAME = "El mismo que traduce"
HOME = ("localhost", "127.0.0.1", "::1")


def destination(name, base):
    """A dónde va el texto del libro con ese motor, dicho para la persona."""
    info = translate.ENGINES[name]
    if info.get("cli"):
        return (f"{name} usa la sesión de tu equipo. Su proveedor recibe el texto, el glosario y las notas del perfil. "
                "Puede conservar el contenido y consumir cuota o saldo. Usa un límite de peticiones.")
    if info.get("configured"):
        return ("OpenCode usa tus cuentas y puede guardar el texto en su historial. El proveedor o la pasarela "
                "recibe el libro, el glosario y las notas que se envíen. Puede consumir saldo.")
    if info["kind"] == "opencode":
        return ("OpenCode envía el texto, el glosario y las notas al proveedor del modelo gratuito. "
                "Puede guardar el contenido o usarlo para entrenar. No envíes material confidencial.")
    if info["kind"].startswith(translate.PLUGIN):
        return f"El texto va a «{name}», un programa que instalaste en tu equipo. LightScriptor no sabe si lo envía a otro sitio."
    host = {"google": "translate.googleapis.com", "gcloud": "translation.googleapis.com", "deepl": "api.deepl.com"}.get(
        info["kind"]) or urlsplit(base if info.get("custom") else info.get("base", "")).hostname or "un servidor sin indicar"
    if info.get("gateway") or info.get("custom") and host in HOME and urlsplit(base).port in GATEWAYS:
        return ("El texto va a la pasarela de tu equipo, que lo reenvía a los proveedores que tenga puestos: LightScriptor no sabe "
                "cuáles son ni si lo guardan.")
    if host in HOME:
        return "El texto va a un programa de tu equipo. No sale de él, salvo que ese programa lo reenvíe."
    return f"El texto del libro, el glosario y las notas que use el perfil se envían a {host}."


def limits_line(name, model, base=""):
    """Lo que se sabe de ese modelo, y qué se hace con lo que no."""
    info = translate.ENGINES[name]
    if info["kind"] not in translate.AI:
        return ""
    data, dots = translate.capabilities(info, model, base=base), lambda n: f"{n:,}".replace(",", ".")
    room = f"{dots(data.window)} tokens de ventana y {dots(data.output)} de respuesta"
    if info.get("cli"):
        return f"Estimación prudente: {room}. El precio depende de tu cuenta."
    if info.get("custom"):
        return (f"Modelo propio: se cuenta con {room}. Si le diste más memoria, ponlo en «Ventana del modelo»."
                + (" Su dirección no es la de un modelo de tu equipo: puede cobrar, y no se sabe cuánto." if data.price is None else ""))
    if known(model) is None:
        return f"No se conocen los límites de «{model or 'sin modelo'}»: se usan valores prudentes ({room}). Su precio tampoco se conoce." \
            if data.price is None else f"No se conocen los límites de «{model}»: se usan valores prudentes ({room})."
    return f"«{model}»: {room}." + (" Con una pasarela no se sabe el precio." if data.price is None else "")


def _work_out(found, turn, book, order, ids):
    """En un hilo: el plan de ids, su estimación y una fila por capítulo."""
    try:
        plan, chapters = session.plan_for(book, order, ids), collections.OrderedDict()
        for lot in plan.lots:
            row = chapters.setdefault(lot.chapter.id, [lot.chapter.title, 0, 0, 0, 0])
            for n, more in enumerate((len(session.ids_of(lot)), 1, lot.requests + bool(lot.review), lot.input + lot.review), 1):
                row[n] += more
        found.put((turn, plan.estimate(), list(chapters.values()), len(plan.problems)))
    except Exception as e:
        sidefiles.log_error(f"Plan de la traducción: {type(e).__name__}: {e}")
        found.put((turn, None, [], 0))


def _number(value, most, special, step=1, tip=""):
    field = QSpinBox()
    field.setRange(0, most)
    field.setSingleStep(step)
    field.setGroupSeparatorShown(True)
    field.setSpecialValueText(special)  # el 0
    field.setValue(int(value) if isinstance(value, int | float) else 0)
    field.setToolTip(tip)
    return field


class Limits:
    """Los tres topes, cada uno en su campo: requests, tokens y usd. El 0 es «Sin tope»."""

    def __init__(self, saved=None):
        self.requests = _number(0, 1_000_000, "Sin tope", 10)
        self.tokens = _number(0, 2_000_000_000, "Sin tope", 10_000)
        self.usd = QDoubleSpinBox()
        self.usd.setRange(0, 10_000)
        self.usd.setDecimals(2)
        self.usd.setSingleStep(0.25)
        self.usd.setSpecialValueText("Sin tope")
        self.fields = (("Peticiones", self.requests), ("Tokens", self.tokens), ("Dinero (USD)", self.usd))
        self.show(saved)

    def show(self, saved):
        saved = saved if isinstance(saved, dict) else {}
        for name, field in (("requests", self.requests), ("tokens", self.tokens), ("usd", self.usd)):
            field.setValue(type(field.value())(saved.get(name) or 0) if isinstance(saved.get(name), int | float | None) else 0)

    def chosen(self):
        return {"requests": self.requests.value(), "tokens": self.tokens.value(), "usd": round(self.usd.value(), 2)}


def show_plan(ui):
    owner, prefs = ui.owner, ui.prefs
    box, column = owner.dialog("Plan y presupuesto", modal=True, parent=ui.win)
    box.resize(860, 640)
    profile, about = QComboBox(), qtk.label("", "muted")
    about.setWordWrap(True)
    for name, data in translate.PROFILES.items():
        profile.addItem(data.title, name)
    profile.setCurrentIndex(profile.findData(translate.profile_name(prefs)))
    workers = _number(prefs.get("workers"), 8, "Automático", tip="Peticiones a la vez. Automático: 3, o 1 con un modelo local y con "
                                                                 "Google sin clave. Si el servicio pide calma, baja sola.")
    letters = _number(prefs.get("letters"), 20_000, "Automático", 500, "Letras de cada lote como mucho. Menos letras: más peticiones y "
                                                                       "menos que repetir si una falla.")
    window = _number(prefs.get("window"), 2_000_000, "Automática", 1024, "Tokens que caben en el modelo entre lo que recibe y lo que "
                                                                         "responde. Solo hace falta si el modelo no se conoce.")
    limits = Limits(prefs.get("budget"))
    reviewer, review_model = QComboBox(), QLineEdit(str(prefs.get("review_model") or ""))
    reviewer.addItem(SAME, "")
    for name, info in translate.ENGINES.items():
        if info["kind"] in translate.AI:
            reviewer.addItem(name, name)
    reviewer.setCurrentIndex(max(0, reviewer.findData(prefs.get("review_engine") or "")))
    review_model.setPlaceholderText(SAME)
    classic = QCheckBox("Guardar como antes, solo en el archivo de junto al libro")
    classic.setChecked(bool(prefs.get("classic")))
    classic.setToolTip("Sin base de datos local: no se puede continuar un trabajo cortado de golpe y guardar tarda más. Vale al volver a "
                       "abrir «Traducir».")

    deferred = QCheckBox("Envío aplazado: a mitad de precio y sin prisa (solo Claude)")
    deferred.setChecked(bool(prefs.get("deferred")))
    later = qtk.label("", "muted")
    later.setWordWrap(True)

    column.addLayout(qtk.row(qtk.label("Perfil:"), profile, 1))
    column.addWidget(about)
    left, right, both = QFormLayout(), QFormLayout(), QHBoxLayout()
    for title, form, fields in (("QUÉ SE ENVÍA", left, (("Peticiones a la vez", workers), ("Letras por lote", letters),
                                                       ("Ventana del modelo (tokens)", window), ("Revisa con", reviewer),
                                                       ("Modelo que revisa", review_model))),
                                ("TOPE DE CADA TRABAJO", right, limits.fields)):
        side = QVBoxLayout()
        side.addWidget(qtk.label(title, "muted"))
        for text, field in fields:
            form.addRow(text, field)
            field.setAccessibleName(text)
        side.addLayout(form)
        side.addStretch(1)
        both.addLayout(side, 1)
    note = qtk.label("Antes de cada envío se aparta lo máximo que podría costar: si no cabe, el trabajo se detiene ahí, con lo hecho "
                     "guardado. Cuentan los reintentos, los resúmenes y la revisión.", "muted")
    note.setWordWrap(True)
    right.addRow(note)
    column.addLayout(both)
    where = qtk.label("", "muted")
    where.setWordWrap(True)
    column.addWidget(where)
    column.addWidget(deferred)
    column.addWidget(later)
    table = qtk.RowList(("title", "units", "lots", "requests", "input"),
                        {"title": "Capítulo", "units": "Párrafos", "lots": "Lotes", "requests": "Peticiones", "input": "Entrada"},
                        {"units": 90, "lots": 70, "requests": 100, "input": 110})
    table.setAccessibleName("Plan por capítulo")
    column.addWidget(table, 1)
    total = qtk.label()
    total.setWordWrap(True)  # al final dice lo que no cabe en una petición: cortado con «…» no se leía
    profile.setAccessibleName("Perfil")
    column.addWidget(total)
    found, turn = queue.Queue(), [0]

    def chosen():
        """Las preferencias con lo elegido aquí, sin guardarlo todavía."""
        name, model = reviewer.currentData(), review_model.text().strip()
        return {"profile": profile.currentData(), "chapter": profile.currentData() == "completo", "workers": workers.value(),
                "letters": max(500, letters.value()) if letters.value() else 0, "window": window.value(),
                "review_engine": name, "review_model": model, "classic": classic.isChecked(),
                "deferred": deferred.isChecked(),
                "budget": limits.chosen()}

    def renew(*_):
        name, data = ui.engine.currentText(), translate.PROFILES[profile.currentData()]
        ai = translate.ENGINES[name]["kind"] in translate.AI
        about.setText(data.about if ai else f"{name} traduce frase a frase: no usa el perfil. {data.about}")
        where.setText(" ".join(filter(None, (destination(name, ui.base.text().strip()), limits_line(name, ui.model.currentText().strip(),
                                                                                                          ui.base.text().strip())))))
        able = deferrable(ui.order_for("translate", chosen=chosen()))
        deferred.setEnabled(able or deferred.isChecked())
        later.setText(TERMS + (" Se pregunta antes de cada entrega." if able else " Con el motor elegido no lo hay.")
                      if able or deferred.isChecked() else "")
        later.setVisible(bool(later.text()))
        turn[0] += 1
        qtk.after(200, work_out, turn[0])

    def work_out(mine):
        if not shiboken6.isValid(box) or mine != turn[0]:
            return
        away = ui.book.store.away()
        ids = [ui.rows[i][0] for i, state in ui.state.items() if state == "Pendiente" and ui.rows[i][0] not in away]
        if not ids:
            table.delete(*table.get_children())
            total.setText("No queda nada pendiente de traducir en la lista.")
            return
        total.setText("Calculando…")
        threading.Thread(target=_work_out, args=(found, mine, ui.book, ui.order_for("translate", chosen=chosen()), ids),
                         daemon=True).start()
        qtk.after(30, wait, mine)

    def wait(mine):
        if not shiboken6.isValid(box) or mine != turn[0]:
            return
        got = None
        while not found.empty() and (got is None or got[0] != mine):  # uno viejo y lento puede llegar después del bueno
            got = found.get_nowait()
        if got is None or got[0] != mine:
            qtk.after(60, wait, mine)
            return
        _, sums, chapters, problems = got
        table.delete(*table.get_children())
        table.insert_batch("", [(str(n), (row[0], *(f"{value:,}".replace(",", ".") for value in row[1:])), ())
                                for n, row in enumerate(chapters)])
        if sums is None:
            total.setText("No se pudo calcular el plan: el motivo está en el registro. Se puede traducir igual.")
            return
        text = f"Lo pendiente de la lista: {translate.summary_line(sums)}"
        if sums["repair"]:
            text += f" · hasta {sums['repair']:,} tokens más si hay que repasar mucho".replace(",", ".")
        if problems:
            text += f" · {convert.counted(problems, 'párrafo no cabe', 'párrafos no caben')} en una petición"
        total.setText(text)

    def accept():
        prefs.update(chosen())
        ui.remember()
        ui.show_engine()
        ui.count()
        box.close()

    for field in (workers, letters, window, *(field for _, field in limits.fields)):
        field.valueChanged.connect(renew)
    for field in (profile, reviewer):
        field.currentIndexChanged.connect(renew)
    deferred.toggled.connect(renew)
    review_model.editingFinished.connect(renew)
    column.addWidget(classic)
    column.addLayout(qtk.row(1, qtk.button("Aceptar", accept, "primary"), qtk.button("Cancelar", box.close)))
    renew()
    box.parts = {"profile": profile, "about": about, "workers": workers, "letters": letters, "window": window, "requests": limits.requests,
                 "tokens": limits.tokens, "usd": limits.usd, "reviewer": reviewer, "review_model": review_model, "classic": classic, "deferred": deferred, "where": where,
                 "table": table, "total": total, "accept": accept}
    ui.win.plan_box = box
    box.show()
    return box
