"""Los avisos de español de «Traducir»: ortografía e informe de calidad de lo traducido, sin parar la ventana."""
import queue
import threading
import traceback

import shiboken6
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QMenu

from lnc.editor import editor
from lnc.motor import convert, translate
from lnc.qt import qtk
from lnc.util import sidefiles

from .views import MARKUP, WARN_ROLE


def _words(text):
    return list(dict.fromkeys(convert.spell_words(MARKUP.sub(" ", text))))


def _report(found, pairs, glossary, known):
    """En un hilo: con un libro entero tarda un segundo. known: {id: (texto, palabras)} de la última vez."""
    try:
        words = {k: known[k] if known.get(k, ("",))[0] == text else (text, _words(text)) for k, text in pairs}
        found.put((translate.quality(pairs, glossary), words))
    except Exception:
        found.put(({}, {}))
        sidefiles.log_error(traceback.format_exc())


def bind_spanish(ui):
    """Pone en ui: send_words, stop_spell, add_word, spell_menu, check y terms."""
    win, owner, work, done, rows, spell, warnings, box = (ui.win, ui.owner, ui.work, ui.done, ui.rows, ui.spell, ui.warnings,
                                                          ui.translation_box)

    def spanish():
        return ui.dst.currentData() == "es"  # la ortografía y los avisos de calidad solo saben de español

    def send_words(words):
        """Manda al proceso de ortografía las palabras que aún no revisó; lo arranca si hace falta."""
        if not spanish():
            return
        skip = convert.spell_skip(owner.words)
        new = {w for w in set(words) - spell["checked"] if convert.spell_candidate(w, skip)}
        if not new:
            return
        if not spell["proc"]:
            spell["proc"] = editor.start_spell_process()
            if not spell["proc"]:
                return  # sin ortografía, lo demás sigue
            qtk.after(300, poll_spell)
        try:
            spell["proc"][0].put(("check", sorted(new)))
            spell["checked"] |= new
        except (OSError, ValueError):
            spell["proc"] = None

    def poll_spell():
        if not spell["proc"] or not shiboken6.isValid(win):
            return
        new = set()
        while True:
            try:
                reply = spell["proc"][1].get_nowait()
            except queue.Empty:
                break
            except (OSError, ValueError, EOFError):
                spell["proc"] = None
                return
            if reply[0] == "unknown":
                new |= set(reply[1]) - spell["unknown"]
            elif reply[0] == "suggestions":
                spell["suggestions"][reply[1]] = reply[2]
        if new:
            spell["unknown"] |= new
            warn()
        if spell["proc"][2].is_alive():
            qtk.after(300, poll_spell)
        else:
            spell["proc"] = None

    def stop_spell():
        if spell["proc"]:
            spell["proc"][0].put(None)  # el hilo termina; lo aprendido ya está en self.words
            spell["proc"] = None

    def misspelled():
        """Palabras que el diccionario no conoce y la serie no da por buenas."""
        return spell["unknown"] - convert.spell_skip(owner.words) if spanish() else set()

    def add_word(word):
        """Al diccionario de la serie (el de «Ortografía…»): no se vuelve a marcar en ningún tomo."""
        if word not in owner.words:
            owner.words.append(word)
            owner.save_review()
        warn()

    def spell_menu(pos):
        """Clic derecho en la traducción, en español: sugerencias de la falta de ahí y lo de siempre."""
        cursor = box.cursorForPosition(pos)
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        word, menu = cursor.selectedText(), QMenu(box)
        if word and word.lower() in ui.look.unknown:
            suggestions = spell["suggestions"].get(word)
            if suggestions is None and spell["proc"]:
                try:
                    spell["proc"][0].put(("first", word))
                except (OSError, ValueError):
                    spell["proc"] = None
            for suggestion in suggestions or ():
                action = menu.addAction(suggestion, lambda s=suggestion: cursor.insertText(s))
                font = action.font()
                font.setBold(True)
                action.setFont(font)
            if not suggestions:  # llegan en un momento: al volver a pulsar ya están
                menu.addAction("Buscando sugerencias: vuelve a pulsar" if suggestions is None
                               else "Sin sugerencias").setEnabled(False)
            menu.addAction("Añadir al diccionario de la serie", lambda: add_word(word))
            menu.addSeparator()
        menu.addAction("Deshacer", box.undo)
        menu.addSeparator()
        menu.addAction("Cortar", box.cut)
        menu.addAction("Copiar", box.copy)
        menu.addAction("Pegar", box.paste)
        menu.addAction("Seleccionar todo", box.selectAll)
        menu.exec(box.mapToGlobal(pos))

    def warn(found=None):
        """Pone en cada fila sus avisos de español: los del informe de calidad (found, si llega uno nuevo) y las
        palabras que no están en el diccionario. La tarjeta dice cuántos; el detalle, al elegir la fila."""
        if found is not None:
            work["quality"] = found
        unknown, before = misspelled(), {k: len(lines) for k, lines in warnings.items()}
        ui.look.set_unknown(unknown)
        warnings.clear()
        for k in ui.index if spanish() else ():
            if k not in done:
                continue
            lines = [f"{title}: {problem}" for title, problem in work["quality"].get(k, ())]
            text, words = spell["words"].get(k, ("", ()))
            if unknown:
                words = words if text == done[k]["text"] else _words(done[k]["text"])
                lines += [f"No está en el diccionario: «{w}»" for w in words if w in unknown]
            if lines:
                warnings[k] = lines
        for k in before.keys() | warnings.keys():
            many = len(warnings.get(k, ()))
            if many != before.get(k, 0):
                for iid in ui.index.get(k, ()):
                    ui.table.rows[iid].setData(2, WARN_ROLE, many or None)
        ui.count(filters=ui.chips["warn"].isChecked())
        ui.notes()

    def terms():
        """El glosario con el que se traduce: el de este tomo y lo que solo dicen los demás de la serie."""
        return work["series"].glossary(owner.tr_glossary, owner.tr_cards)

    def names():
        """Cómo debe quedar escrito cada nombre en la traducción, para el informe de calidad."""
        return [*owner.glossary, *(b for _, b in terms() if b), *work["series"].names]

    def check(later=True):
        """Revisa el español de las traducciones de la lista: ortografía (en su proceso) e informe de calidad (en un hilo).
        later=False, ya."""
        work["check"] += 1  # un informe pedido antes ya no vale
        if not spanish():
            warn({})
            return
        pairs = [(k, done[k]["text"]) for k in ui.index if k in done]
        job, found = work["check"], queue.Queue()

        def arrived():
            quality, spell["words"] = found.get_nowait()
            send_words(w for _, words in spell["words"].values() for w in words)
            warn(quality)

        def wait():
            if not shiboken6.isValid(win) or job != work["check"]:
                return
            try:
                arrived()
            except queue.Empty:
                qtk.after(200, wait)

        if not later:
            _report(found, pairs, names(), spell["words"])
            arrived()
            return
        threading.Thread(target=_report, args=(found, pairs, names(), spell["words"]), daemon=True).start()
        qtk.after(200, wait)

    ui.send_words, ui.stop_spell, ui.add_word, ui.spell_menu = send_words, stop_spell, add_word, spell_menu
    ui.check, ui.terms, ui.typed_words = check, terms, lambda: send_words(_words(box.toPlainText()))
