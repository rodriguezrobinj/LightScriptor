"""«Audiolibro…»: los capítulos y cómo van, qué voz tiene cada uno, cómo se pronuncia lo raro, y el archivo que sale."""
import queue
import tempfile
import threading
import time
from pathlib import Path

import shiboken6
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QHeaderView, QMenu, QProgressBar, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from lnc.motor import audio, convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import filedialog, messagebox
from lnc.sesion import audiobook as engine
from lnc.ventana import narrative

TITLE = "Audiolibro"
SAMPLE = "Esta es mi voz. ¿Te gusta cómo suena?"
VOICES_URL = "https://huggingface.co/rhasspy/piper-voices/tree/main/es"
SURE = .6  # con menos seguridad de quién habla, lo lee el narrador
SECONDS = 1000  # cada cuánto se mira cómo va la grabación


def play(path):
    """Suena un WAV sin parar la ventana; None lo calla."""
    try:
        import winsound
    except ImportError:  # fuera de Windows, con el programa del sistema
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        return
    winsound.PlaySound(str(path) if path else None, winsound.SND_FILENAME | winsound.SND_ASYNC if path else winsound.SND_PURGE)


def clock(seconds):
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60:02} min" if minutes >= 60 else f"{minutes} min" if minutes else f"{round(seconds)} s"


def show(app):
    if app.raise_tool("audio_window"):
        return app.audio_window
    view = View(app)
    app.audio_window = view.win
    view.win.view = view
    view.win.show()
    return view.win


class View:
    def __init__(self, app):
        self.app, self.book, self.pdf = app, app.book, app.pdf
        self.data, self.where = engine.load(app.pdf), engine.folder(app.pdf)
        self.temp = tempfile.TemporaryDirectory(prefix="lnepub-escucha-", ignore_cleanup_errors=True)
        self.sample, self.known = 0, []
        self.win, column = app.dialog(f"{TITLE} · {app.book.title}")
        self.win.resize(*theme.DIALOG["l"])
        self.tabs = QTabWidget()
        column.addWidget(self.tabs, 1)
        for title, build in (("Capítulos", self._chapter_page), ("Voces", self._voice_page), ("Pronunciación", self._spelling_page)):
            page = QWidget()
            build(QVBoxLayout(page))
            self.tabs.addTab(page, title)
        self.status = qtk.label("", "muted")
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        self.win.finished.connect(lambda _: play(None))
        self.fill_voices()
        self.fill_spelling()
        self.renew()
        self.beat()

    # Capítulos
    def _chapter_page(self, column):
        self.table = qtk.RowList(("title", "time", "state"), {"title": "Capítulo", "time": "Dura", "state": "Estado"}, {"time": 110, "state": 190})
        self.table.setAccessibleName("Capítulos del audiolibro")
        self.table.double_clicked.connect(lambda _: self.listen())
        column.addWidget(self.table, 1)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName("Progreso de la grabación")
        column.addWidget(self.bar)
        self.record_btn = qtk.button("Grabar todo", self.record, "primary")
        self.stop_btn = qtk.button("Parar", self.stop)
        self.listen_btn = qtk.button("Escuchar", self.listen)
        self.listen_btn.setToolTip("El capítulo elegido, con lo que ya está grabado. Otra vez, se calla.")
        self.one_btn = qtk.button("Grabar solo este", lambda: self.record(only=True))
        self.skip_btn = qtk.button("Dejar fuera", self.skip)
        self.save_btn = qtk.menu_button("Guardar como", QMenu(self.win))
        for kind, name in engine.KINDS.items():
            self.save_btn.menu().addAction(f"{name}…", lambda kind=kind: self.export(kind))
        self.clean_btn = qtk.button("Borrar lo grabado…", self.forget)
        column.addLayout(qtk.row(self.listen_btn, self.one_btn, self.skip_btn, self.clean_btn, 1, self.save_btn, self.stop_btn, self.record_btn))

    # Voces
    def _voice_page(self, column):
        about = qtk.label("Sin voz propia, a un personaje lo lee el narrador. Lo que cambies solo vuelve a grabar sus frases.", "muted")
        about.setWordWrap(True)
        column.addWidget(about)
        self.people = QTableWidget(0, 6)
        self.people.setHorizontalHeaderLabels(["Quién", "Diálogos", "Voz", "Velocidad", "Tono", ""])
        self.people.verticalHeader().hide()
        self.people.setAccessibleName("Reparto de voces")
        head = self.people.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in ((2, 250), (5, 105)):  # el contenido no cuenta lo que ocupa un botón o una lista
            head.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.people.setColumnWidth(col, width)
        column.addWidget(self.people, 1)
        self.piper = qtk.label("", "muted")
        self.piper.setWordWrap(True)
        column.addWidget(self.piper)
        column.addLayout(qtk.row(qtk.button("Corregir quién habla…", self.fix_speakers), 1,
                                 qtk.button("Ver voces de Piper", lambda: QDesktopServices.openUrl(QUrl(VOICES_URL))),
                                 qtk.button("Carpeta de Piper…", self.choose_piper)))

    def fill_voices(self):
        folder = self.app.settings.get("audio_piper") or ""
        self.voices = audio.voices(folder)
        self.piper.setText(f"Piper: {folder}" if audio.find_piper(folder) else "Voces neuronales gratis: " + audio.PIPER_TIP)
        lines = [line for _, line in narrative.spoken(self.app) if line.sure >= SURE and line.speaker]
        said = {}
        for line in lines:
            said[line.speaker] = said.get(line.speaker, 0) + 1
        names = [audio.NARRATOR, *sorted({*said, *(n for n in self.data["cast"] if n)}, key=lambda n: (-said.get(n, 0), n))]
        cast = self.data["cast"]
        if not (cast.get(audio.NARRATOR) or {}).get("voice") and self.voices:  # la primera del idioma del libro
            lang = (self.app.lang_var.get() or "es").split("-")[0]
            cast[audio.NARRATOR] = {"voice": next((v for v, _, code in self.voices if code.startswith(lang)), self.voices[0][0]), "rate": 1.0, "pitch": 0}
        self.people.setRowCount(0)
        self.people.setRowCount(len(names))
        self.rows = {}
        for n, who in enumerate(names):
            mine = cast.get(who) or {}
            shown = who or "Narrador"
            for col, text in ((0, shown), (1, str(said.get(who, "")) if who else "")):
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.people.setItem(n, col, item)
            voice, rate, pitch = QComboBox(), QDoubleSpinBox(), QSpinBox()
            if who:
                voice.addItem("La del narrador", "")
            for ident, name, lang in self.voices:
                voice.addItem(f"{name} ({lang})", ident)
            if mine.get("voice") and voice.findData(mine["voice"]) < 0:
                voice.addItem("No está en este equipo", mine["voice"])
            voice.setCurrentIndex(max(0, voice.findData(mine.get("voice", ""))))
            rate.setRange(.5, 2)
            rate.setSingleStep(.05)
            rate.setPrefix("×")
            rate.setValue(mine.get("rate", 1.0))
            pitch.setRange(-10, 10)
            pitch.setValue(int(mine.get("pitch", 0)))
            pitch.setToolTip("Más grave o más agudo. Las voces de Piper no lo admiten.")
            for col, widget, name in ((2, voice, "Voz"), (3, rate, "Velocidad"), (4, pitch, "Tono")):
                widget.setAccessibleName(f"{name} de {shown}")
                self.people.setCellWidget(n, col, widget)
            hear = qtk.button("Escuchar", lambda _=False, who=who: self.hear(who))
            hear.setAccessibleName(f"Escuchar a {shown}")
            self.people.setCellWidget(n, 5, hear)
            self.rows[who] = voice, rate, pitch
            voice.currentIndexChanged.connect(lambda _, who=who: self.cast_changed(who))
            rate.valueChanged.connect(lambda _, who=who: self.cast_changed(who))
            pitch.valueChanged.connect(lambda _, who=who: self.cast_changed(who))

    def cast_changed(self, who):
        voice, rate, pitch = self.rows[who]
        given = {"voice": voice.currentData() or "", "rate": round(rate.value(), 2), "pitch": pitch.value()}
        pitch.setEnabled(not given["voice"].startswith("piper:"))
        if who and not given["voice"] and given["rate"] == 1 and not given["pitch"]:
            self.data["cast"].pop(who, None)
        else:
            self.data["cast"][who] = given
        self.keep()

    def hear(self, who, text=SAMPLE):
        """Una frase corta con esa voz, en otro hilo: Piper tarda en cargar la suya."""
        voice, rate, pitch = self.rows[who]
        ident = voice.currentData() or self.rows[audio.NARRATOR][0].currentData()
        if not ident:
            messagebox.showinfo(TITLE, "No hay ninguna voz instalada. Añade una en Configuración de Windows → Hora e idioma → Voz, o usa Piper.",
                                parent=self.win)
            return
        self.sample += 1
        out, mine = Path(self.temp.name) / f"{self.sample}.wav", self.sample
        self.status.setText("Preparando la voz…")

        def ready(problem):
            if shiboken6.isValid(self.win) and mine == self.sample:
                self.status.setText(problem or "")
                if not problem:
                    play(out)
        folder, lang, speed, tone = self.app.settings.get("audio_piper") or "", self.app.lang_var.get() or "es", rate.value(), pitch.value()

        def work():
            try:
                audio.preview(audio.say(text, self.data["spelling"]), out, ident, speed, tone, lang, folder)
                return ""
            except convert.BookError as e:
                return str(e)
        answer = queue.Queue()

        def wait():
            if answer.empty():
                qtk.after(50, wait)
            else:
                ready(answer.get())
        threading.Thread(target=lambda: answer.put(work()), daemon=True).start()
        wait()

    def choose_piper(self):
        folder = filedialog.askdirectory(title="Carpeta con piper.exe y sus voces")
        if not folder:
            return
        if not audio.find_piper(folder) or not audio.piper_voices(folder):
            messagebox.showerror(TITLE, "En esa carpeta no están piper.exe y una voz (.onnx con su .onnx.json).\n\n" + audio.PIPER_TIP, parent=self.win)
            return
        self.app.settings["audio_piper"] = folder
        self.app.save_settings()
        self.fill_voices()

    def fix_speakers(self):
        story = narrative.show(self.app)
        names = [story.tabs.tabText(n) for n in range(story.tabs.count())]
        story.tabs.setCurrentIndex(next((n for n, name in enumerate(names) if "habla" in name), 0))
        story.win.finished.connect(lambda _: shiboken6.isValid(self.win) and (self.fill_voices(), self.renew()))

    # Pronunciación
    def _spelling_page(self, column):
        about = qtk.label("Cómo se lee una palabra que la voz dice mal: «Subaru» como «Súbaru», «Re:Zero» como «re cero». Vale para el libro entero; "
                          "el texto del libro no cambia.", "muted")
        about.setWordWrap(True)
        column.addWidget(about)
        self.words = QTableWidget(0, 2)
        self.words.setHorizontalHeaderLabels(["Palabra", "Suena como"])
        self.words.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.words.verticalHeader().hide()
        self.words.setAccessibleName("Pronunciación")
        self.words.itemChanged.connect(lambda _: self.spelling_changed())
        column.addWidget(self.words, 1)
        self.slow = QDoubleSpinBox()
        self.slow.setRange(.3, 3)
        self.slow.setSingleStep(.1)
        self.slow.setPrefix("×")
        self.slow.setValue(self.data["slow"])
        self.slow.setAccessibleName("Silencios entre párrafos y escenas")
        self.slow.valueChanged.connect(lambda value: (self.data.update(slow=round(value, 2)), self.keep()))
        column.addLayout(qtk.row(qtk.button("Añadir", self.add_word), qtk.button("Quitar", self.drop_word), qtk.button("Escuchar", self.hear_word), 1,
                                 qtk.label("Silencios"), self.slow))

    def fill_spelling(self):
        self.words.blockSignals(True)
        self.words.setRowCount(len(self.data["spelling"]))
        for n, pair in enumerate(self.data["spelling"]):
            for col, text in enumerate(pair):
                self.words.setItem(n, col, QTableWidgetItem(text))
        self.words.blockSignals(False)

    def spelling_changed(self):
        cell = lambda n, col: (self.words.item(n, col).text().strip() if self.words.item(n, col) else "")  # noqa: E731
        self.data["spelling"] = [[cell(n, 0), cell(n, 1)] for n in range(self.words.rowCount()) if cell(n, 0) and cell(n, 1)]
        self.keep()

    def add_word(self):
        n = self.words.rowCount()
        self.words.insertRow(n)
        self.words.setItem(n, 0, QTableWidgetItem(""))
        self.words.editItem(self.words.item(n, 0))

    def drop_word(self):
        if self.words.currentRow() >= 0:
            self.words.removeRow(self.words.currentRow())
            self.spelling_changed()

    def hear_word(self):
        item = self.words.item(self.words.currentRow(), 0)
        if item and item.text().strip():
            self.hear(audio.NARRATOR, item.text())

    # Lo que hay
    def keep(self):
        engine.save(self.pdf, self.data)
        self.renew()

    def renew(self):
        """El guion con lo elegido ahora, y cómo va cada capítulo."""
        app = self.app
        chapters, removed, breaks = app.prepare_output()
        self.parts = chapters, removed, app.write_options(breaks)
        speakers = {line.block: line.speaker for _, line in narrative.spoken(app) if line.sure >= SURE and line.speaker}
        self.chapters, self.texts, self.picture = engine.script(app.book, *self.parts, speakers, self.data)
        chosen = self.table.current()
        self.known = []
        self.table.delete(*self.table.get_children())
        self.table.insert_batch("", [(str(n), (c.title, "", ""), ()) for n, c in enumerate(self.chapters)])
        self.states()
        if self.chapters:
            self.table.selection_set(chosen if chosen and self.table.exists(chosen) else "0")

    def wanted(self):
        return [c for c in self.chapters if c.title not in self.data["skip"]]

    def states(self):
        cast, live = self.data["cast"], self.app.recording
        done = total = 0
        now = []
        for n, chapter in enumerate(self.chapters):
            have, all_of = audio.ready(self.where, chapter, cast), len(chapter.fragments)
            out = chapter.title in self.data["skip"]
            if not out:
                done, total = done + have, total + all_of
            state = ("No va" if out else "Grabado" if have == all_of else f"Grabando · {100 * have // all_of} %"
                     if live and live.running and live.at is not None and live.at.title == chapter.title else f"Falta el {100 - 100 * have // all_of} %" if have else "Sin grabar")
            now.append((clock(audio.estimate(chapter, cast)), state))
            if n >= len(self.known) or self.known[n] != now[n]:
                self.table.set(str(n), "time", now[n][0])
                self.table.set(str(n), "state", state)
        self.known = now
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)
        recording = bool(live and live.running)
        self.record_btn.setEnabled(not recording and done < total)
        self.one_btn.setEnabled(not recording)
        self.stop_btn.setEnabled(recording)
        self.clean_btn.setEnabled(not recording)
        self.save_btn.setEnabled(not recording and 0 < total == done)
        return done, total

    def beat(self):
        if not shiboken6.isValid(self.win):
            self.temp.cleanup()
            return
        live = self.app.recording
        if live and not getattr(live, "told", False):
            done, total = self.states()
            if live.running:
                self.status.setText(f"Grabando {done} de {total} fragmentos. Puedes seguir trabajando, y pararlo cuando quieras: lo grabado se queda.")
            else:
                live.told = True
                self.status.setText(live.error or ("Grabación parada: lo hecho se conserva." if live.stop.is_set() else
                                                   f"Grabado · {convert.counted(len(self.wanted()), 'capítulo')} · "
                                                   f"{engine.sidefiles.file_size(engine.size(self.pdf))}"))
        qtk.after(SECONDS, self.beat)

    # Lo que se hace
    def picked(self):
        chosen = self.table.current()
        return self.chapters[int(chosen)] if chosen else None

    def record(self, only=False):
        if self.app.recording and self.app.recording.running:
            return
        if not (self.data["cast"].get(audio.NARRATOR) or {}).get("voice"):
            self.tabs.setCurrentIndex(1)
            self.status.setText("Elige primero la voz del narrador.")
            return
        chapters = [self.picked()] if only and self.picked() else self.wanted()
        self.renew()  # el libro pudo cambiar mientras tanto
        titles = {c.title for c in chapters}
        self.app.recording = engine.Recording(self.where, [c for c in self.chapters if c.title in titles], engine.audio.clean_cast(self.data["cast"]),
                                              self.app.lang_var.get() or "es", self.app.settings.get("audio_piper") or "")
        self.states()

    def stop(self):
        if self.app.recording:
            self.app.recording.cancel()
            self.status.setText("Parando…")

    def skip(self):
        chapter = self.picked()
        if chapter:
            skip = self.data["skip"]
            skip.remove(chapter.title) if chapter.title in skip else skip.append(chapter.title)
            engine.save(self.pdf, self.data)
            self.states()

    def listen(self):
        """El capítulo elegido, con lo que tenga grabado."""
        if getattr(self, "until", 0) > time.monotonic():
            self.until = 0
            play(None)
            return
        chapter = self.picked()
        have = [f for f in chapter.fragments if audio.ready(self.where, audio.Chapter("", [f]), self.data["cast"])] if chapter else []
        if not have:
            self.status.setText("Ese capítulo aún no está grabado.")
            return
        play(None)
        self.sample += 1
        out = Path(self.temp.name) / f"{self.sample}.wav"
        times = audio.join(self.where, audio.Chapter(chapter.title, have), self.data["cast"], out)
        self.until = time.monotonic() + times[-1][2]
        play(out)

    def forget(self):
        if messagebox.askyesno(TITLE, f"¿Borrar lo grabado de este libro ({engine.sidefiles.file_size(engine.size(self.pdf))})? "
                               "Los archivos que ya guardaste no se tocan.", parent=self.win):
            play(None)
            engine.forget(self.pdf)
            self.states()

    def export(self, kind):
        app = self.app
        if kind != "wav" and not audio.ffmpeg():
            messagebox.showinfo(TITLE, audio.FFMPEG_TIP, parent=self.win)
            return
        self.renew()
        if self.states()[0] < self.states()[1]:
            self.status.setText("El libro cambió desde que se grabó: graba lo que falta antes de guardarlo.")
            return
        if kind in ("mp3", "wav"):
            out = filedialog.askdirectory(title="Carpeta para los archivos")
            out = out and str(Path(out) / f"{app.out_name('')} (audio)")
        else:
            ext = f".{kind}"
            name = f"{app.out_name('')}{' (audio)' if kind == 'epub' else ''}{ext}"
            out = filedialog.asksaveasfilename(filetypes=[(engine.KINDS[kind], f"*{ext}")], initialdir=app.pdf.parent, initialfile=name)
            out = out and (out if out.lower().endswith(ext) else out + ext)
        if not out:
            return
        if Path(out).resolve() == Path(self.pdf).resolve():
            messagebox.showerror(TITLE, "Ese es el archivo original: elige otro nombre.", parent=self.win)
            return
        cast = audio.clean_cast(self.data["cast"])
        names = {ident: name for ident, name, _ in self.voices}
        meta = {"title": app.title_var.get().strip() or app.pdf.stem, "author": app.author_var.get().strip(), "lang": app.lang_var.get().strip(),
                "narrator": names.get(cast[audio.NARRATOR]["voice"], ""), "description": app.description}

        def done(result):
            files, problems = result
            app.progress.setValue(0)
            app.status.setText(f"Guardado: {Path(out).name}" + (" (con avisos)" if problems else ""))
            if not shiboken6.isValid(self.win):
                return
            self.status.setText(f"Guardado en {out}. " + (" ".join(problems) if problems else "Comprobado: duración, orden, capítulos y datos."))
            app.open_external(files[0], folder=True)
        parts = (app.book, *self.parts[:2], self.parts[2], self.texts) if kind == "epub" else None
        app.run(engine.deliver, (kind, out, self.where, self.wanted(), cast, meta, self.picture, parts), done, report=True,
                busy=f"Guardando {engine.KINDS[kind]}…", parent=self.win)
