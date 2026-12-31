"""Gramática mientras se escribe: tras una pausa se revisan los párrafos cambiados y el del cursor. Lo revisado se recuerda por
el texto exacto del párrafo, así que una respuesta tardía nunca marca ni cambia uno que ya dice otra cosa."""
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import shiboken6
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from lnc.editor import editor
from lnc.motor import convert, grammar, privacy
from lnc.motor.grammar_live import WAIT, LiveCheck
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.ventana.report import issue_key

from .language_tools import GRAMMAR_KINDS

AT_ONCE = 8  # párrafos por petición: los más cercanos al cursor


@dataclass
class LiveIssue(convert.Issue):
    """Un aviso del texto de ahora, aún sin guardar en el libro. live: la clave de ese texto; options: por qué cambiarlo."""
    live: str = ""
    options: tuple = ()


def _letters(block):
    """(texto que se revisa, posiciones) del párrafo de la hoja; sin texto, ("", [])."""
    if not block.isValid() or not editor._is_text(block) or block.blockFormat().property(editor.HEADING):
        return "", []
    return grammar.without_notes(block.text())


class LiveGrammarMixin:
    """La revisión al escribir. begin_live lo deja a cero en cada sesión."""

    def begin_live(self):
        self.live, self.live_rules = {}, None  # {clave del texto: fallos} de esta sesión y las reglas con que se enseñan
        self.live_check = getattr(self, "live_check", None) or LiveCheck()
        self.live_check.cancel()
        self.live_source = None  # idioma, servidor y reglas de lo guardado en live
        self.live_action.setChecked(self.live_on())

    def live_remote(self):
        """El perfil del servidor si el texto saldría de este equipo; "" si no."""
        engine, base, *_ = self.app.grammar_engine()
        here = engine == "local" or engine == "custom" and urlsplit(base).hostname in ("localhost", "127.0.0.1", "::1")
        return "" if here else grammar.profile(engine, base)

    def live_on(self):
        """Encendida y, si el servidor es de fuera, aceptado ese servidor: cambiar de motor no manda el texto a otro sitio."""
        settings, remote = self.app.settings, self.live_remote()
        return bool(settings.get("grammar_live")) and (not remote or settings.get("grammar_live_remote") == remote)

    def toggle_live(self, on):
        """Revisar → Gramática → «Revisar mientras escribo»."""
        remote, settings = self.live_remote(), self.app.settings
        engine, base, user, key = self.app.grammar_engine()
        if on and (engine == "custom" and not base or engine == "premium" and not (user and key)):
            messagebox.showinfo("Gramática", "Faltan los datos del servidor: escríbelos en Opciones → Ortografía.", parent=self.win)
            on = False
        elif on and remote and not messagebox.askyesno(
                "Revisar mientras escribo", f"Cada párrafo que escribas se enviará para revisarlo.\n\n{privacy.grammar_check(engine, base).notice}\n\n"
                "¿Permitirlo? Se puede apagar aquí mismo cuando quieras.", parent=self.win):
            on = False
        elif on and not remote and engine == "local" and not self.app.local_grammar(self.win, lambda: self.closed or self.toggle_live(True)):
            on = False
        settings["grammar_live"] = on
        if on:
            settings["grammar_live_remote"] = remote
        self.app.save_settings()
        self.live_action.setChecked(on)
        if on:
            self.tell("La gramática se revisa mientras escribes")
            self.check_live()
        else:
            self.live_check.cancel()

    def live_later(self):
        """Tras cada cambio de la hoja: se espera a que se deje de escribir."""
        if self.live_on():
            self.later("live", WAIT[self.app.grammar_engine()[0]], self.check_live)

    def check_live(self):
        """Pregunta por los párrafos cambiados sin revisar, los más cercanos al cursor primero; lo que estuviera en camino se
        corta."""
        if self.closed or not self.live_on() or not shiboken6.isValid(self.sheet):
            return
        self.live_rules = None  # se pudieron cambiar en «Gramática avanzada»
        engine, base, user, key = self.app.grammar_engine()
        path, lang, profile = source = self.app.grammar_source()
        if engine == "local":
            server = self.app.lt_server
            if not server or server[0].poll() is not None:  # el editor se abrió con la opción ya encendida
                if not grammar.installed(path.parent) and not self.app.local_grammar(self.win, self.check_live):
                    return
                server = self.app.lt_server
            base = server[1]
        if source != self.live_source:
            self.live, self.live_source = dict(grammar.load(*source)), source
        here = self.sheet.textCursor().block()
        blocks = [b for b in [here, *self.sheet.changed_blocks()] if b.isValid()]
        texts = dict.fromkeys(_letters(b)[0] for b in sorted(blocks, key=lambda b: abs(b.blockNumber() - here.blockNumber())))
        limit = grammar.LIMITS[engine]
        texts = [t for t in texts if t and grammar.key(t) not in self.live and len(t) * 2 < limit][:AT_ONCE]
        if not texts:
            self.refresh_marks()
            return
        self.live_check.ask(texts, base, lang, user, key, limit, picky=profile.endswith(":picky"), tag=source)
        self.later("live_poll", 120, self.poll_live)

    def poll_live(self):
        """La respuesta: se guarda por el texto y se pintan los párrafos que aún lo dicen."""
        if self.closed or not shiboken6.isValid(self.sheet):
            return
        answer = self.live_check.poll()
        if answer is None:
            self.later("live_poll", 120, self.poll_live)
            return
        source, found, error = answer
        if error:
            self.tell(f"Gramática al escribir: {error}")
            return
        if source != self.app.grammar_source():  # cambió el idioma o el motor mientras contestaba
            return
        self.live.update(found)
        if self.app.done is None:  # «Revisar gramática» en curso escribe el mismo archivo
            try:
                grammar.merge(*source, found)
            except grammar.GrammarError as e:
                self.tell(str(e).splitlines()[0])
        self.refresh_marks()
        self.check_live()  # los que no cupieron

    def live_issues(self, block):
        """Los avisos del texto que el párrafo tiene ahora, si se revisó. En uno sin cambiar ya los da el informe."""
        if not getattr(self, "live", None) or not self.live_on():
            return []
        text, positions = _letters(block)
        rows = self.live.get(grammar.key(text)) if text else None
        if rows is None or any(i.kind in GRAMMAR_KINDS for i in self.book_issues(block)):
            return []
        if self.live_rules is None:
            self.live_rules = self.app.grammar_rule_set()
        out = []
        for start, length, message, options, rule, category in self.live_rules.apply(text, rows):
            at, wrong = grammar.place_of(positions, start, length), text[start:start + length]
            if at is None:
                continue
            kind, name, level = grammar.KINDS[1] if category in grammar.STYLE else grammar.KINDS[0]
            issue = LiveIssue(kind, editor.source_of(block), 0, level, f"{name}: «{wrong[:40]}»", message or "LanguageTool lo marca.",
                              f"Cambiar «{wrong}» por «{options[0]}»." if options else "Revisa la frase.",
                              after=(options or [""])[0], edit=(0, 0, options[0]) if options else None,
                              text=text[max(0, start - 30):start + length + 30], span=at, live=grammar.key(text), options=tuple(options))
            if issue_key(issue) not in self.app.ignored:
                out.append(issue)
        return out

    def fix_live(self, issue, option=None):
        """Cambia solo lo señalado, con la letra que tenía y en un paso de deshacer. Si el párrafo ya dice otra cosa, nada."""
        here, best = self.sheet.textCursor().blockNumber(), None
        block = self.sheet.document().firstBlock()
        while block.isValid():
            if grammar.key(_letters(block)[0]) == issue.live and (best is None or abs(block.blockNumber() - here) < abs(best.blockNumber() - here)):
                best = block
            block = block.next()
        if best is None:
            QApplication.beep()
            self.tell("El párrafo ya cambió: ese aviso no vale")
            return False
        start, end = (qtk.u16(best.text(), n) for n in issue.span)
        cursor = QTextCursor(best)
        cursor.setPosition(best.position() + start + 1)
        look = cursor.charFormat()  # el de la primera letra señalada, no el de la anterior
        cursor.setPosition(best.position() + start)
        cursor.setPosition(best.position() + end, QTextCursor.MoveMode.KeepAnchor)
        cursor.beginEditBlock()
        cursor.insertText(issue.options[0] if option is None else option, look)
        cursor.endEditBlock()
        self.refresh_marks()
        self.tell("Aviso arreglado · Ctrl+Z para deshacer")
        return True

    @staticmethod
    def fix_preview(issue):
        """El texto con el arreglo, alrededor de lo que cambia: «…estoy seguro de que se…»."""
        if isinstance(issue, LiveIssue):
            return issue.after
        after = re.sub(r"\s+", " ", convert.line_text(issue.edit[2]).removeprefix("# "))
        start = issue.span[0] if issue.span else 0
        left = max(0, after.rfind(" ", 0, max(start - 12, 0)) + 1)
        right = after.find(" ", min(start + 36, len(after)))
        right = len(after) if right < 0 else right
        return ("…" if left else "") + after[left:right].strip() + ("…" if right < len(after) else "")

    def fix_actions(self, menu, issue, run=lambda work: work()):
        """Los arreglos de un aviso en el menú del clic derecho: uno por cada alternativa."""
        if isinstance(issue, LiveIssue):
            for option in issue.options:
                menu.addAction(f"Cambiar por «{option}»" if option else "Quitar lo señalado",
                               lambda o=option: run(lambda: self.fix_live(issue, o)))
        elif issue.edit:
            menu.addAction(f"Arreglar: «{self.fix_preview(issue)}»" if issue.edit[2] else "Arreglar: quitar este párrafo",
                           lambda: run(lambda: self.fix_issue(issue, go_next=False)))
