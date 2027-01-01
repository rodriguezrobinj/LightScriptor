"""Tarjetas de la lista de «Traducir» y el diálogo «Coherencia…»."""
import re

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap, QTextLayout
from PySide6.QtWidgets import QComboBox, QLabel, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from lnc.motor import convert, translate
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.ventana.attribution import BADGE, GOOGLE


MARKUP = re.compile(r"</?(?:i|b|sup|sc)>")  # cursiva y negrita de section_text: en la lista no se leen las etiquetas
ENGINE_ROLE = Qt.ItemDataRole.UserRole + 9
LANG_ROLE = Qt.ItemDataRole.UserRole + 7  # («EN → ES», otro destino que el elegido) de una fila de «Traducir»
WARN_ROLE = Qt.ItemDataRole.UserRole + 8  # avisos de español de la traducción de una fila de «Traducir»
DONE_STATES = ("Traducido", "Revisado", "Aplicado")  # estados de «Traducir» que junta el filtro «Traducidos»


def lang_code(code):
    """«EN», «ES»…; «auto» queda como «Auto»: no se sabe qué idioma detectó el motor."""
    return "Auto" if code == "auto" else code.upper()


def _two_lines(text, font, width):
    """Las dos primeras líneas de text a ese ancho; la segunda acaba en «…» si queda más."""
    layout = QTextLayout(text, font)
    layout.beginLayout()
    line = layout.createLine()
    if not line.isValid():
        layout.endLayout()
        return ["", ""]
    line.setLineWidth(width)
    end = line.textStart() + line.textLength()
    layout.endLayout()
    return [text[:end].rstrip(), QFontMetrics(font).elidedText(text[end:].strip(), Qt.TextElideMode.ElideRight, width)]


class _Cards(QStyledItemDelegate):
    """Fila de «Traducir» como tarjeta: el original arriba y su traducción debajo, dos líneas cada uno, sin las
    etiquetas <i> y <b>; en la columna del estado, un punto de su color. Con columnas de una línea, un párrafo
    largo y su traducción se leían como un solo bloque."""
    PAD = 5  # con 7 cada párrafo pedía 85 px y solo cabían dos filas y media

    def __init__(self, tree, colors):
        super().__init__(tree)
        self.google = QPixmap(BADGE)
        self.colors = colors  # () -> (colores del tema, de los estados): cambian al cambiar de tema

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(),
                     4 * QFontMetrics(option.font).lineSpacing() + 3 * self.PAD)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        tones, states = self.colors()
        item = self.parent().itemFromIndex(index)
        step = QFontMetrics(opt.font).lineSpacing()
        box = option.rect.adjusted(self.PAD + 4, self.PAD, -self.PAD, -self.PAD)
        painter.save()
        painter.setPen(QColor(tones["line"]))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        if index.column() == 0:
            original, translation = item.text(0), item.text(1)
            head = QFont(opt.font)
            head.setBold(original.startswith("# "))
            original = MARKUP.sub("", convert.split_prefix(original)[1])
            hint = QFont(opt.font)
            hint.setItalic(True)
            blocks = [(original, head, tones["muted"]),
                      (MARKUP.sub("", translation), head, tones["ink"]) if translation
                      else ("Sin traducir", hint, tones["muted"])]
            engine = index.data(ENGINE_ROLE)
            badge = self.google if engine == GOOGLE else None
            width = box.width() - (badge.width() + 12 if badge else 0)
            parts = [(font, color, [p for p in _two_lines(text, font, max(width, 1)) if p]) for text, font, color in blocks]
            if badge:
                x, top = box.right() - badge.width(), box.center().y() - badge.height() // 2
                painter.fillRect(x - 4, top - 4, badge.width() + 8, badge.height() + 8, Qt.GlobalColor.white)
                painter.drawPixmap(x, top, badge)
            # Los dos juntos y en el centro de la fila: un original de una línea no deja hueco antes de su traducción
            y = option.rect.top() + (option.rect.height() - step * sum(len(p) for *_, p in parts) - self.PAD // 2) // 2
            for font, color, lines in parts:
                painter.setFont(font)
                painter.setPen(QColor(color))
                for part in lines:
                    painter.drawText(QRect(box.left(), y, box.width(), step),
                                     Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, part)
                    y += step
                y += self.PAD // 2
        else:
            state = item.text(index.column())
            color = QColor(states.get(state, tones["muted"]))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            pair, warned = index.data(LANG_ROLE), index.data(WARN_ROLE)
            middle = option.rect.center().y() - (bool(pair) + bool(warned)) * step // 2  # con sus líneas debajo
            painter.drawEllipse(QRectF(box.left(), middle - 4, 8, 8))
            painter.setPen(color)
            painter.drawText(QRect(box.left() + 14, middle - step // 2, box.width() - 14, step),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, state)
            below = middle + step // 2
            if pair:  # «EN → JA» en color de aviso si no es el destino elegido: traducido a otro idioma por error
                text, wrong = pair
                font = QFont(opt.font)
                font.setBold(wrong)
                painter.setFont(font)
                painter.setPen(QColor(tones["warn"] if wrong else tones["muted"]))
                painter.drawText(QRect(box.left() + 14, below, box.width() - 14, step),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
                below += step
            if warned:  # erratas y avisos de calidad de la traducción
                painter.setFont(opt.font)
                painter.setPen(QColor(tones["warn"]))
                painter.drawText(QRect(box.left() + 14, below, box.width() - 14, step),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                                 "▲ " + convert.counted(warned, "aviso"))
        painter.restore()



def bind_views(ui):
    """Pone en ui el diálogo coherence."""
    win, owner, work, done = ui.win, ui.owner, ui.work, ui.done
    table, status = ui.table, ui.status

    def coherence():
        """Términos del original que la traducción escribe de varias formas: se elige una, entra en el glosario de
        la serie y la lista deja a la vista los párrafos con las otras, para retraducirlos o corregirlos. No se
        cambia el texto solo: el género y el número romperían la frase."""
        ui.keep()
        pairs = [(k, p.text, done[k]["text"]) for k, p in ui.places.items() if k in done]
        found = translate.inconsistent(pairs, work["series"].glossary(owner.tr_glossary, owner.tr_cards))
        if not found:
            messagebox.showinfo("Coherencia", "No se ve ningún término traducido de varias formas."
                                if pairs else "Aún no hay nada traducido que comparar.", parent=win)
            return
        box, inner = owner.dialog("Coherencia de términos", modal=True)
        box.resize(780, 520)
        note = qtk.label("Estos nombres y términos del original están traducidos de más de una forma. Elige uno, "
                      "la forma que debe quedar y «Usar esta forma»: entra en el glosario y la lista te deja "
                      "los párrafos con las otras formas para retraducirlos o corregirlos.", "muted")
        note.setWordWrap(True)
        inner.addWidget(note)
        terms = qtk.RowList(("term", "forms"), {"term": "Término del original", "forms": "Cómo está traducido"},
                            {"term": 220}, stretch="forms")
        for n, (term, forms) in enumerate(found):
            terms.insert("", "end", iid=str(n), values=(term, " · ".join(f"«{f}» {len(keys)}" for f, keys in forms)))
        inner.addWidget(terms, 1)
        choice = QComboBox()
        choice.setMinimumContentsLength(30)

        def show_forms():
            choice.clear()
            for iid in terms.selection()[:1]:
                choice.addItems([form for form, _ in found[int(iid)][1]])

        def use():
            if not terms.selection() or choice.currentIndex() < 0:
                return
            term, forms = found[int(terms.selection()[0])]
            owner.tr_glossary = [pair for pair in owner.tr_glossary if pair[0] != term] + [[term, choice.currentText()]]
            owner.tr_cards.get("terms", {}).get(term, {}).pop("state", None)  # ya no es una propuesta de la IA: lo eligió alguien
            owner.save_review()  # el glosario va con la serie: que no dependa de otro guardado
            others = {k for n, (_, keys) in enumerate(forms) if n != choice.currentIndex() for k in keys}
            box.close()
            if ui.scope.currentData() is not None:  # los párrafos pueden estar en cualquier capítulo
                ui.scope.setCurrentIndex(0)
                ui.fill()
            else:
                ui.refresh(set(done))  # el término nuevo deja en «Dudoso» los que no lo siguen
            work["only"] = others
            ui.chips["all"].setChecked(True)
            ui.search.clear()
            ui.lang_filter.setCurrentIndex(0)
            ui.show_rows()
            table.clearSelection()
            shown = [iid for iid, item in table.rows.items() if not item.isHidden()]
            for iid in shown:
                table.rows[iid].setSelected(True)
            if shown:
                table.see(shown[0])
            status.setText(f"{convert.counted(len(shown), 'párrafo', 'párrafos')} con otra forma de «{term}»: pulsa "
                           f"«Retraducir selección» o corrígelos a mano. Un filtro vuelve a mostrar todos.")

        terms.selected.connect(show_forms)
        terms.selection_set("0")
        show_forms()
        inner.addLayout(qtk.row(QLabel("Forma que debe quedar:"), choice, 1,
                             qtk.button("Usar esta forma", use, "primary"), qtk.button("Cerrar", box.close)))
        box.show()
        win.coherence_box = {"box": box, "table": terms, "forms": choice, "use": use}

    ui.coherence = coherence
