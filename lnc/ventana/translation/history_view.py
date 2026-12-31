"""«Historial de trabajos…»: qué se pidió para este libro, cómo va cada capítulo, cómo acabó y cuánto gastó."""
import time

import shiboken6

from lnc.motor import translate
from lnc.motor.translate import money
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.sesion.translation import remote
from lnc.util.system import disk_reason

LOTS = {"guardado": "guardados", "fallo": "con fallo", "pendiente": "sin enviar", "cancelado": "cancelados",
        "desconocido": "sin saber cómo acabaron", "enviado": "en camino", "recibido": "por guardar"}
CHAPTER = {"guardado": "Guardados", "enviado": "En camino", "recibido": "Por guardar", "fallo": "Con fallo",
           "desconocido": "Sin saber", "cancelado": "Cancelados", "pendiente": "Sin enviar"}  # estado del lote -> columna de «Por capítulo»


def show_history(ui, chosen=None):
    """chosen: el número del trabajo que sale elegido; si no, el último."""
    try:
        jobs, waiting = ui.book.store.jobs(), {job["id"] for job in remote.waiting(ui.book)}
    except OSError as e:
        messagebox.showerror("Historial de trabajos", f"No se pudo leer: {disk_reason(e)}", parent=ui.win)
        return None
    dots = lambda n: f"{int(n):,}".replace(",", ".")  # noqa: E731
    box, column = ui.owner.dialog("Historial de trabajos", modal=True, parent=ui.win)
    box.resize(*theme.DIALOG["l"])
    about = qtk.label("Los últimos trabajos de este libro. El coste es el que dice o deja calcular el servicio; lo que se envió y no "
                      "contestó cuenta por lo máximo que pudo costar.", "muted")
    about.setWordWrap(True)
    column.addWidget(about)
    table = qtk.RowList(("title", "mode", "state", "requests", "tokens", "usd"),
                        {"title": "Motor", "mode": "Trabajo", "state": "Estado", "requests": "Peticiones", "tokens": "Tokens",
                         "usd": "USD"}, {"mode": 100, "state": 110, "requests": 90, "tokens": 110, "usd": 80})
    table.setAccessibleName("Trabajos de este libro")
    column.addWidget(table, 1)
    detail = qtk.label("", "muted")
    detail.setWordWrap(True)
    column.addWidget(detail)
    chapters = qtk.RowList(("title", *CHAPTER), {"title": "Capítulo", **CHAPTER}, dict.fromkeys(CHAPTER, 95))
    chapters.setAccessibleName("Párrafos de cada capítulo en este trabajo")
    column.addWidget(chapters, 1)

    def told(job):
        """El coste: «—» si en ese trabajo no se sabía el precio."""
        try:
            price = translate.Order.load(job["request"]).price
        except (KeyError, TypeError):  # un motor que ya no existe
            price = None
        return money(job["spent"]["usd"]) if price is not None else "—"

    table.insert_batch("", [(str(n), (
        f"{time.strftime('%d-%m-%Y %H:%M', time.localtime(job['made']))} · {job['request'].get('engine', '')}"
        + (f" · {job['request']['model']}" if job["request"].get("model") else ""),
        "Revisar" if job["request"].get("mode") == "review" else "Traducir", job["state"].capitalize(), dots(job["spent"]["requests"]),
        dots(job["spent"]["tokens"]), told(job)), ()) for n, job in enumerate(jobs)])

    def pick():
        chosen = table.selection()
        if not chosen:
            return
        job = jobs[int(chosen[0])]
        for button in (ask_btn, stop_btn):
            button.setVisible(job["id"] in waiting)
        lots = ", ".join(f"{n} {LOTS.get(state, state)}" for state, n in sorted(job["lots"].items()))
        profile = translate.PROFILES.get(job["request"].get("profile"))
        detail.setText("\n".join(filter(None, (
            f"Lotes: {lots or 'ninguno'}." + (f" Perfil: {profile.title}." if profile else ""), job["error"]))))
        by_chapter(job["id"])

    def by_chapter(job):
        """Los párrafos de cada capítulo según cómo va su lote; mientras el trabajo sigue, al día cada segundo."""
        chosen = table.selection()
        if not shiboken6.isValid(box) or not chosen or jobs[int(chosen[0])]["id"] != job:
            return
        try:
            found = ui.book.store.progress(job)
        except OSError:  # el libro se cerró o el disco falla: se queda lo último
            return
        old = {chapters.set(i, "title"): i for i in chapters.get_children()} if chapters.job == job else {}
        if not old:
            chapters.delete(*chapters.get_children())
        for n, (title, states) in enumerate(found.items()):
            cells = [dots(states[s]) if states.get(s) else "" for s in CHAPTER]
            if title not in old:
                chapters.insert("", "end", iid=str(n), values=(title, *cells))
            else:
                for state, cell in zip(CHAPTER, cells):
                    if chapters.set(old[title], state) != cell:
                        chapters.set(old[title], state, cell)
        chapters.job = job
        if any(j.id == job for j in ui.book.jobs):
            qtk.after(1000, by_chapter, job)

    def picked():
        return jobs[int(table.selection()[0])] if table.selection() else None

    def talk(action):
        """Habla con el servicio y vuelve a enseñar el historial con lo que contestó: la ventana de detrás no se ve bien."""
        job = picked()

        def again():
            if shiboken6.isValid(box):
                box.close()
                fresh = show_history(ui, job["id"])
                if fresh:
                    fresh.parts["detail"].setText(f"{ui.status.text()}\n{fresh.parts['detail'].text()}")

        if action(job, again):
            for button in (ask_btn, stop_btn):
                button.setEnabled(False)
            detail.setText(ui.status.text())

    ask_btn = qtk.button("Consultar ahora", lambda: talk(ui.collect))
    stop_btn = qtk.button("Cancelar en el servicio…", lambda: talk(ui.cancel_remote))
    ask_btn.hide()
    stop_btn.hide()
    chapters.job = None
    table.selected.connect(pick)
    if jobs:
        table.selection_set(str(next((n for n, job in enumerate(jobs) if job["id"] == chosen), 0)))
    else:
        detail.setText("Todavía no hay ninguno.")
    column.addLayout(qtk.row(ask_btn, stop_btn, 1, qtk.button("Cerrar", box.close)))
    box.parts = {"table": table, "detail": detail, "chapters": chapters, "ask": ask_btn, "stop": stop_btn}
    ui.win.history_box = box
    box.show()
    return box
