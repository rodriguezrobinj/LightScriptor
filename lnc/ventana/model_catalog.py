"""Catálogo por motor. Las etiquetas visibles nunca forman parte del identificador enviado."""
from datetime import datetime
import queue
import threading
import time
from urllib.parse import urlsplit

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QInputDialog, QPushButton, QStyledItemDelegate

from lnc.motor import translate
from lnc.qt import qtk


def price(name, model, base, rates):
    info = translate.ENGINES[name]
    if info.get("cli"):
        return "Según tu plan"
    if model in rates:
        return rates[model]
    if info["kind"] == "opencode" and not info.get("configured") and model.startswith("opencode/") and model.endswith("-free"):
        return "Gratis"
    if name == "OpenRouter" and model.endswith(":free"):
        return "Gratis"
    if info.get("configured") or info.get("gateway"):
        if model.endswith((":free", "-free")):
            return "Anunciado gratis"
        return "Según pasarela"
    if info.get("custom"):
        try:
            if urlsplit(base).hostname in ("localhost", "127.0.0.1", "::1"):
                return "Local · coste variable"
        except ValueError:
            pass
    if name in ("OpenAI (ChatGPT)", "Claude", "DeepSeek"):
        return "De pago"
    if name == "Gemini":
        return "Según tu plan"
    return "Precio desconocido"


def stamp():
    return datetime.now().strftime("%d/%m/%Y %H:%M")


def catalog(data, name):
    catalogs = data.get("catalogs")
    entry = catalogs.get(name) if isinstance(catalogs, dict) else None
    return entry if isinstance(entry, dict) and isinstance(entry.get("ids"), list) else {}


def save(data, name, result):
    previous = catalog(data, name)
    old = previous.get("checks", {})
    data.setdefault("catalogs", {})[name] = {
        "pending": [m for m in previous.get("pending", []) if m in result],
        "retry_at": previous.get("retry_at", 0),
        "ids": list(result), "rates": getattr(result, "rates", {}), "updated": stamp(),
        "checks": {m: old[m] for m in result if m in old}}


class Labels(QStyledItemDelegate):
    """El desplegable muestra precio y última prueba. La selección sigue siendo texto puro."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        label = index.data(Qt.ItemDataRole.UserRole)
        if label:
            option.text = f"{label}   |   {option.text}"


class FreeFilter(QCheckBox):
    """Filtra la vista sin cambiar el motor ni sustituir un modelo elegido por otro."""

    def __init__(self, box, data, shown, base, detail):
        super().__init__("Solo gratuitos y activos")
        self.setToolTip("Gratis y con una última prueba de conexión correcta. No se envían consultas al filtrar.")
        self.box, self.data, self.shown, self.base, self.detail = box, data, shown, base, detail
        self.toggled.connect(self.apply_filter)
        box.activated.connect(self.manual)

    def manual(self, index):
        if not self.isChecked() and index == self.box.count() - 1:
            old = self.box.property("chosen") or ""
            text, ok = QInputDialog.getText(self, "Modelo", "Nombre del modelo:", text=old)
            qtk.set_choice(self.box, text.strip() if ok and text.strip() else old)

    def apply_filter(self, checked):
        self.data["free_active"][self.shown["name"]] = checked
        self.refresh()

    def refresh(self):
        name = self.shown["name"]
        info = translate.ENGINES[name]
        self.setVisible("model" in info and not info.get("cli"))
        selected = self.data["models"].get(name) or info.get("model", "")
        entry = catalog(self.data, name)
        items = entry.get("ids", [])
        with QSignalBlocker(self), QSignalBlocker(self.box):
            self.setChecked(not info.get("cli") and bool(self.data["free_active"].get(name)))
            if self.isChecked():
                checks = entry.get("checks", {})
                pending = set(entry.get("pending", ()))
                eligible = [m for m in items if m not in pending and price(name, m, self.base.text(), entry.get("rates", {})) == "Gratis"
                            and checks.get(m, "").startswith("Activo · ")]
                self.box.clear()
                self.box.addItems(eligible)
                self.box.setCurrentIndex(self.box.findText(selected))
            else:
                qtk.fill_choices(self.box, items, selected)
        self.describe()

    def describe(self):
        name = self.shown["name"]
        describe(self.box, name, self.data, self.base.text(), self.detail, self.isChecked())
        if self.isChecked() and self.box.currentIndex() < 0:
            saved = self.data["models"].get(name) or translate.ENGINES[name].get("model", "")
            message = ("Elige un modelo de la lista." if self.box.count() else
                       "Sin coincidencias. Pulsa «Probar todos los gratuitos» o desmarca el filtro.")
            self.detail.setText(message + (f" Se conserva la selección anterior: {saved}." if saved else ""))
            self.detail.show()


def describe(box, name, data, base, detail, filtered):
    entry = catalog(data, name)
    offered = set(entry.get("ids", ()))
    pending = set(entry.get("pending", ()))
    checks, rates = entry.get("checks", {}), entry.get("rates", {})
    current = ""
    for i in range(box.count() if filtered else box.count() - 1):
        model = box.itemText(i)
        state = checks.get(model, "Sin probar")
        if model in pending and model in checks:
            state = f"Pendiente · anterior: {state}"
        if entry.get("updated") and model not in offered:
            state = "Fuera del catálogo"
        label = f"{price(name, model, base, rates)} · {state}"
        box.setItemData(i, label)
        caption = f"{model} · {label}"
        box.setItemData(i, caption, Qt.ItemDataRole.ToolTipRole)
        box.setItemData(i, caption, Qt.ItemDataRole.AccessibleTextRole)
        if i == box.currentIndex():
            current = label
    if entry.get("updated"):
        current += ("   |   " if current else "") + f"Catálogo del {entry['updated']}"
    detail.setText(current)
    detail.setVisible(bool(current))


def record(entry, model, error):
    if model in entry.get("pending", ()):
        entry["pending"].remove(model)
    state = {"cuota": "Límite temporal", "clave": "Sin acceso", "saldo": "Sin saldo",
             "modelo": "No disponible"}.get(getattr(error, "kind", ""), "Prueba fallida")
    entry.setdefault("checks", {})[model] = f"{state if error else 'Activo'} · {stamp()}"


def _resume_at(when):
    return "Vuelve a probar a partir del " + datetime.fromtimestamp(when).strftime("%d/%m a las %H:%M:%S") + "."


def _check_free(name, key, base, events, stop, pending=()):
    """Actualiza las tarifas antes de enviar la frase. No lee widgets ni datos del libro."""
    translate.set_cancel_event(stop)
    try:
        result = translate.models(name, key, base)
        if not result:
            events.put(("end", "El proveedor no devolvió modelos. Se conserva la lista anterior."))
            return
        rates = getattr(result, "rates", {})
        free = list(dict.fromkeys(m for m in result if price(name, m, base, rates) == "Gratis"))
        # Tras una interrupción, empieza por los que no llegaron a probarse.
        waiting = set(pending)
        free.sort(key=lambda model: model not in waiting)
        events.put(("list", (result, free)))
        uncertain = False
        delay = 3.2 if name == "OpenRouter" else 0.5
        for index, model in enumerate(free):
            if stop.is_set() or (index and stop.wait(delay)):
                break
            events.put(("start", model))
            # Evita que un modelo incompatible consuma la cuota repitiendo la misma prueba.
            door = translate.Gate(budget=translate.Budget(requests=1), stop=stop, retries=0)
            door.probing = True
            translate.set_gate(door)
            error = None
            try:
                translate.translate(name, ["The moon shines."], "en", "es", model=model, api_key=key, base=base)
            except translate.TranslateCancelled:
                break
            except translate.TranslateError as exc:
                error = exc
            if stop.is_set():
                break
            events.put(("check", (model, error)))
            if error and error.kind == "cuota":
                scope = getattr(error, "scope", "account")
                remaining = error.retry_at - time.time()
                if scope == "account" or (scope == "unknown" and (uncertain or remaining > 30)):
                    when = error.retry_at
                    if not when and name == "OpenRouter":
                        when = time.time() + 60
                    if when:
                        events.put(("pause", when))
                    events.put(("end", str(error)))
                    return
                if scope == "unknown" and index + 1 < len(free):
                    pause = max(5, int(remaining) + 1)
                    events.put(("notice", f"Límite temporal (429). Esperando {pause} s antes del siguiente modelo…"))
                    if stop.wait(pause):
                        break
                uncertain = scope == "unknown"
            else:
                uncertain = False
                if error and error.kind in ("saldo", "clave", "politica"):
                    events.put(("end", str(error)))
                    return
        events.put(("end", "" if free else "El catálogo no indica modelos con tarifa gratuita confirmada."))
    except Exception as exc:
        events.put(("end", str(exc) or "No se pudo consultar el proveedor."))
    finally:
        translate.set_gate(None)
        translate.set_cancel_event(None)


class CheckFree(QPushButton):
    title = "Probar todos los gratuitos"

    def __init__(self, only, engine, key, search, probe, status):
        super().__init__(self.title)
        self.setToolTip("Actualiza el catálogo y prueba cada modelo gratuito con una frase ficticia. Consume cuota gratuita.")
        self.only, self.engine, self.key, self.status = only, engine, key, status
        self.controls = (engine, key, only.base, only.box, search, probe)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.read_events)
        self.clicked.connect(self.run_or_cancel)

    def hideEvent(self, event):
        if self.timer.isActive():
            self.cancel()
        super().hideEvent(event)

    def cancel(self):
        self.stop.set()
        translate.abort_requests(self.stop)
        self.setText("Cancelando…")

    def run_or_cancel(self):
        if self.timer.isActive():
            self.cancel()
            return
        self.name = self.engine.currentText()
        info = translate.ENGINES[self.name]
        typed = self.key.text().strip()
        if info.get("key") and not typed:
            self.status(f"Falta la clave de {self.name}.")
            return
        entry = catalog(self.only.data, self.name)
        if entry.get("retry_at", 0) > time.time():
            self.status(_resume_at(entry["retry_at"]))
            return
        pending = tuple(entry.get("pending", ()))
        base = self.only.base.text().strip() if info.get("custom") else ""
        self.stop, self.events = threading.Event(), queue.Queue()
        self.done = self.total = self.active = 0
        for control in self.controls:
            control.setEnabled(False)
        self.setText("Cancelar pruebas")
        self.status("Actualizando el catálogo antes de probar…")
        self.timer.start(100)
        threading.Thread(target=_check_free, args=(self.name, typed, base, self.events, self.stop, pending),
                         daemon=True).start()

    def read_events(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                return
            if kind == "list":
                result, free = value
                self.total = len(free)
                save(self.only.data, self.name, result)
                catalog(self.only.data, self.name).update(pending=list(free), retry_at=0)
                self.only.refresh()
            elif kind == "notice":
                self.status(value)
            elif kind == "pause":
                catalog(self.only.data, self.name)["retry_at"] = value
            elif kind == "start":
                self.status(f"Probando {self.done + 1} de {self.total} · {value}")
            elif kind == "check":
                model, error = value
                self.done += 1
                self.active += int(error is None)
                record(catalog(self.only.data, self.name), model, error)
                self.only.refresh()
            elif kind == "end":
                self.timer.stop()
                for control in self.controls:
                    control.setEnabled(True)
                self.setText(self.title)
                reason = "Pruebas canceladas." if self.stop.is_set() else value
                counts = f"Probados: {self.done} de {self.total}. Activos: {self.active}." if self.total else ""
                if self.total > self.done:
                    counts += f" Pendientes: {self.total - self.done}."
                when = catalog(self.only.data, self.name).get("retry_at", 0)
                if when > time.time():
                    reason += " " + _resume_at(when)
                self.status(f"{counts} {reason}".strip())
                return
