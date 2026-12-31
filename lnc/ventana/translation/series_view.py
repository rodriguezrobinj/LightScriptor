"""«Traducir la serie…»: la cola de tomos (lnc.sesion.translation.series_queue) vista desde la ventana. Aquí se eligen los tomos,
su orden y sus topes, y se ve cómo va cada uno; cerrar esta ventana no la para."""
import shiboken6
from PySide6.QtWidgets import QCheckBox

from lnc.motor import convert, privacy, translate
from lnc.motor.translate import money, profile_name
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.sesion import series as series_jobs
from lnc.sesion.translation import series_queue, store
from lnc.sesion.translation.series_queue import DONE, FAILED, READING, RUNNING
from lnc.sesion.work import apart
from lnc.util.system import disk_reason

from .jobs import order_from
from .plan_view import Limits, destination

TITLE = "Traducir la serie"
OUT = "fuera de la cola"
WAIT = 500  # ms entre dos vistazos a la cola


def show_queue(owner, name, paths):
    """La ventana de la cola de la serie name, con los tomos paths. None si no se puede abrir."""
    try:
        queue = series_queue.open_queue(name)
    except store.Busy:
        messagebox.showerror(TITLE, "La cola de esta serie está abierta en otra ventana de LightScriptor.")
        return None
    except OSError as e:
        messagebox.showerror(TITLE, f"No se pudo leer la cola de la serie: {disk_reason(e)}.")
        return None
    old = getattr(queue, "window", None)
    if old and shiboken6.isValid(old) and old.isVisible():  # dos ventanas de la misma cola: cerrar una soltaría la de la otra
        old.raise_()
        old.activateWindow()
        return old
    if not queue.active:
        queue.arrange(paths)
    prefs = owner.settings.get("translate") if isinstance(owner.settings.get("translate"), dict) else {}
    dots = lambda n: f"{int(n):,}".replace(",", ".")  # noqa: E731
    box, column = owner.dialog(f"{TITLE} · {name}")
    box.resize(*theme.DIALOG["l"])
    about, where = qtk.label("", "muted"), qtk.label("", "muted")
    for text in (about, where):
        text.setWordWrap(True)
        column.addWidget(text)
    table = qtk.RowList(("name", "state", "done", "spent", "limit"),
                        {"name": "Tomo", "state": "Estado", "done": "Párrafos", "spent": "Gastado", "limit": "Tope del tomo"},
                        {"state": 140, "done": 130, "spent": 220, "limit": 200}, stretch="name")
    table.setAccessibleName("Tomos de la cola, en el orden en que se traducen")
    column.addWidget(table, 1)
    detail = qtk.label("", "muted")
    alert = qtk.label("", "warn")
    for text in (detail, alert):
        text.setWordWrap(True)
        column.addWidget(text)
    chain = QCheckBox("Cada tomo espera a que termine el anterior")
    chain.setChecked(queue.chain)
    chain.setToolTip("Así cada tomo cuenta con los nombres y términos que se decidieron en los de antes")
    own, whole, showing = Limits(), Limits(queue.limits), [False]  # showing: los campos cambian solos, al elegir otro tomo

    def chosen():
        picked = table.selection()
        return next((v for v in queue.volumes if picked and v.path == picked[0]), None)

    def told(limits):
        parts = [f"{dots(limits['requests'])} pet." if limits.get("requests") else "", f"{dots(limits['tokens'])} tokens"
                 if limits.get("tokens") else "", f"{money(limits['usd'])} USD" if limits.get("usd") else ""]
        return " · ".join(filter(None, parts)) or "Sin tope"

    def cells(volume):
        spent = volume.spent
        return (volume.name, (volume.state if volume.on else OUT).capitalize(), f"{dots(volume.done)} de {dots(volume.total)}" if volume.total
                else "", told(spent) if spent.get("requests") else "", told(volume.limits))

    def renew():
        """La lista al día, sin perder la fila elegida."""
        if list(table.get_children()) != [v.path for v in queue.volumes]:
            before = table.selection()
            table.delete(*table.get_children())
            table.insert_batch("", [(v.path, cells(v), ()) for v in queue.volumes])
            if queue.volumes:
                table.selection_set(before[0] if before and table.exists(before[0]) else queue.volumes[0].path)
        for volume in queue.volumes:
            for name, text in zip(table.columns, cells(volume)):
                if table.set(volume.path, name) != text:
                    table.set(volume.path, name, text)
        look()

    def look():
        """Los botones y el detalle, según el tomo elegido y lo que hace la cola."""
        volume, busy = chosen(), queue.active
        working = bool(volume) and volume.state in (READING, RUNNING)
        for button in (up_btn, down_btn):
            button.setEnabled(bool(volume))
        include_btn.setEnabled(bool(volume) and not working)
        include_btn.setText("Sacar de la cola" if volume and volume.on else "Poner en la cola")
        hold_btn.setEnabled(bool(volume) and volume.on and volume.state != DONE)
        hold_btn.setText("Seguir con este tomo" if volume and volume.held else "Pausar este tomo")
        for field in (*(field for _, field in (*own.fields, *whole.fields)), chain):
            field.setEnabled(not busy and (volume is not None or field is chain or field in [f for _, f in whole.fields]))
        run_btn.setText("Pausar la cola" if busy else "Continuar" if any(v.spent.get("requests") for v in queue.volumes) else "Empezar")
        run_btn.setEnabled(not (busy and queue.stop.is_set()))
        spent, going = queue.spent(), [v for v in queue.volumes if v.on]
        line = (f"{convert.counted(sum(v.state == DONE for v in going), 'tomo terminado', 'tomos terminados')} de {len(going)}"
                + (f" · {told(spent)} gastados en total" if spent["requests"] else ""))
        why, bad = f"{volume.name}: {volume.why}" if volume and volume.why else "", bool(volume) and volume.state == FAILED
        stopping = "Pausando: lo que está en camino se espera y se guarda." if busy and queue.stop.is_set() else ""
        detail.setText("\n".join(filter(None, (line, stopping, "" if bad else why))))
        alert.setText("\n".join(f"▲ {text}" for text in dict.fromkeys(filter(None, (queue.error, why if bad else "")))))
        alert.setVisible(bool(alert.text()))

    def pick():
        showing[0], volume = True, chosen()
        own.show(volume.limits if volume else {})
        showing[0] = False
        look()

    def keep(*_):
        """Los topes escritos, a la cola."""
        if queue.active or showing[0]:
            return
        if chosen():
            chosen().limits = own.chosen()
        queue.chain, queue.limits = chain.isChecked(), whole.chosen()
        queue.save()
        renew()

    def on_chosen(action):
        def act():
            if chosen():
                action(chosen())
                renew()
        return act

    def run():
        if queue.active:
            queue.pause()
            look()
            return
        keep()
        volumes = [v for v in queue.volumes if v.on and v.state != DONE]
        engine = prefs.get("engine") if prefs.get("engine") in translate.ENGINES else ""
        info = translate.ENGINES.get(engine, {})
        api_key = translate.unprotect((prefs.get("keys") or {}).get(engine, "")).strip()
        if not volumes:
            messagebox.showinfo(TITLE, "No hay ningún tomo pendiente en la cola: elige uno y pulsa «Poner en la cola».", parent=box)
            return
        if not engine or info.get("key") and not api_key:
            messagebox.showerror(TITLE, f"Falta la clave de {engine}." if engine else "Elige antes con qué traducir.", parent=box)
            owner.open_options("Traducción", on_close=tell)
            return
        order = order_from(prefs, engine, (prefs.get("models") or {}).get(engine) or info.get("model", ""),
                           prefs.get("base") or info.get("base", ""), prefs.get("src", "auto"), prefs.get("dst", "es"))
        if order.src == order.dst:
            messagebox.showinfo(TITLE, "El idioma de origen y el de destino son el mismo: cámbialo en «Opciones».", parent=box)
            return
        free, flow = order.price == (0.0, 0.0), privacy.translation(engine, order.base, order.model)
        if not messagebox.askyesno(TITLE, (
                f"{convert.counted(len(volumes), 'tomo')} con {engine}{f' · {order.model}' if order.model else ''}, uno tras otro.\n\n"
                f"{flow.notice}\n\nTope de toda la serie: {told(queue.limits).lower()}."
                + ("" if free or any(queue.limits.values()) else " Se gastará lo que haga falta para traducirlos enteros.")
                + "\n\nNo cambia ningún libro: cada tomo se revisa y se aplica en su «Traducir…».\n\n¿Empezar?"), parent=box):
            return
        owner.allow(flow)
        dst = order.dst
        queue.start(order, api_key, lambda path, stop: apart(series_jobs.to_translate, path, dst, stop=stop))
        look()
        qtk.after(WAIT, watch)

    def watch():
        if shiboken6.isValid(box):
            renew()
            if queue.active:
                qtk.after(WAIT, watch)

    def open_volume():
        volume = chosen()
        if volume and owner.open_path(volume.path) is not False:
            box.close()

    def close():
        keep()
        queue.close()
        if queue.active:
            owner.status.setText(f"«{name}» se sigue traduciendo. Para verla o pausarla, «Traducir la serie…» otra vez.")
        box.on_reject = None
        box.close()

    include_btn = qtk.button("Poner en la cola", on_chosen(lambda v: queue.include(v, not v.on)))
    up_btn, down_btn = (qtk.button(text, on_chosen(lambda v, step=step: queue.move(v, step))) for text, step in (("Subir", -1), ("Bajar", 1)))
    hold_btn = qtk.button("Pausar este tomo", on_chosen(lambda v: queue.hold(v, not v.held)))
    run_btn = qtk.button("Empezar", run, "primary")
    column.addLayout(qtk.row(include_btn, up_btn, down_btn, hold_btn, qtk.button("Abrir tomo", open_volume), 1))
    for title, limits, where_ in (("Tope del tomo elegido", own, "del tomo elegido"), ("Tope de toda la serie", whole, "de toda la serie")):
        line = [qtk.label(f"{title}:")]
        for text, field in limits.fields:
            field.setAccessibleName(f"{text}, tope {where_}")
            field.valueChanged.connect(keep)
            line += [qtk.label(text, "muted"), field]
        column.addLayout(qtk.row(*line, 1))
    chain.toggled.connect(keep)
    column.addWidget(chain)
    column.addLayout(qtk.row(1, run_btn, qtk.button("Cerrar", close)))

    def tell():
        """Con qué se va a traducir, según las preferencias de ahora."""
        if not shiboken6.isValid(box):
            return
        prefs.update(owner.settings.get("translate") or {})
        langs = (translate.LANGS.get(prefs.get("src", "auto"), ""), translate.LANGS.get(prefs.get("dst", "es"), ""))
        about.setText("Traduce varios tomos seguidos y guarda cada uno junto a su libro, para revisarlo y aplicarlo después. Sigue "
                      f"aunque cierres esta ventana. Motor: {prefs.get('engine') or 'sin elegir'} · {langs[0]} → {langs[1]} · perfil "
                      f"{translate.PROFILES[profile_name(prefs)].title}. Se cambian en «Opciones» y en «Plan y presupuesto…» de "
                      "«Traducir».")
        if prefs.get("engine") in translate.ENGINES:
            where.setText(destination(prefs["engine"], prefs.get("base") or "",
                                      (prefs.get("models") or {}).get(prefs["engine"], "")))

    tell()
    table.selected.connect(pick)
    renew()
    box.on_reject = close
    box.queue, queue.window = queue, box
    box.parts = {"table": table, "include": include_btn, "up": up_btn, "down": down_btn, "hold": hold_btn, "run": run_btn, "chain": chain,
                 "own": own, "whole": whole, "detail": detail, "alert": alert, "close": close, "about": about, "where": where}
    if queue.active:
        qtk.after(WAIT, watch)
    box.show()
    return box
