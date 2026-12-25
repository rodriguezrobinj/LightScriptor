"""Lo que la hoja dibuja además del texto: títulos, recuadros, tablas, marcas y las barras del margen."""

import math
from pathlib import Path

import re

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QTextCursor,
    QTextTable,
)
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.qt import theme

from .changes import (
    label_font,
    object_boxes,
    paint_removed,
    settle,
)
from .document import (
    dump,
    hidden_title,
    objects_of,
)
from .formats import (
    BOOK_LOOK,
    FONT_SIZE,
    FRAMED,
    FRAME_BORDER,
    FRAME_KIND,
    FRAME_PAD,
    HEADING,
    HIDDEN_MARK,
    LEVEL,
    OPENING,
    SCENE_TITLE,
    SUBTITLE_MARK,
    TABLE_PAD,
    VOID,
    VOID_CHAR,
)
from .heading_style import resolve_heading_color
from .table_doc import cell_box, table_glow, table_of, table_outer_rect


def _glow_obscured(rect, radius, area_f):
    """True si el área sucia queda entera dentro del interior recortado de rect (p. ej. parpadeo del cursor)."""
    pad = float(radius or 0.0) + 1.0
    inner = rect.adjusted(pad, pad, -pad, -pad)
    return inner.isValid() and inner.contains(area_f)


_DASHES = {"dashed": Qt.PenStyle.DashLine, "dotted": Qt.PenStyle.DotLine}  # bordes CSS que no van llenos


def _paint_edge(painter, box, color, style):
    """Un lado del borde de un título (o su línea ::after) que ocupa box: lleno, o a trozos si es dashed o dotted."""
    if style not in _DASHES:
        painter.fillRect(box, color)
        return
    wide, mid = box.width() >= box.height(), box.center()
    painter.setPen(QPen(color, min(box.width(), box.height()), _DASHES[style], Qt.PenCapStyle.FlatCap))
    painter.drawLine(QPointF(box.left(), mid.y()) if wide else QPointF(mid.x(), box.top()),
                     QPointF(box.right(), mid.y()) if wide else QPointF(mid.x(), box.bottom()))


def paint_glow(painter, rect, color, radius=0.0, blur=10.0, spread=1.0, offset_x=0.0, offset_y=0.0):
    """Pinta un resplandor difuminado exterior estilo CSS box-shadow alrededor de rect sin teñir su interior."""
    col = QColor(color)
    if not col.isValid() or col.alpha() <= 0:
        return
    blur = max(0.0, min(40.0, float(blur)))
    spread = max(-10.0, min(20.0, float(spread)))
    reach = math.ceil(max(0.0, spread) + blur * 1.15)
    if reach <= 0 and offset_x == 0 and offset_y == 0:
        return
    base_a = col.alphaF()
    r, g, b = col.red(), col.green(), col.blue()
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    clip_pad = reach + max(abs(offset_x), abs(offset_y)) + 4
    outer_clip = QPainterPath()
    outer_clip.addRect(rect.adjusted(-clip_pad, -clip_pad, clip_pad, clip_pad))
    inner_cut = QPainterPath()
    if radius > 0:
        inner_cut.addRoundedRect(rect, radius, radius)
    else:
        inner_cut.addRect(rect)
    painter.setClipPath(outer_clip.subtracted(inner_cut), Qt.ClipOperation.IntersectClip)

    base_rect = rect.translated(offset_x, offset_y)
    if blur <= 0.5:
        if spread > 0 or offset_x != 0 or offset_y != 0:
            exp = max(0.0, spread)
            painter.setBrush(col)
            rad = radius + exp * 0.5 if radius > 0 else 0.0
            painter.drawRoundedRect(base_rect.adjusted(-exp, -exp, exp, exp), rad, rad)
        painter.restore()
        return

    sigma = blur / 2.0
    inv = 1.0 / (sigma * math.sqrt(2.0))
    cum = 0.0
    for d in range(reach, 0, -1):
        target = base_a * 0.5 * math.erfc((d - spread) * inv)
        if target <= cum + 0.002:
            continue
        layer_a = min(1.0, (target - cum) / max(1e-6, 1.0 - cum))
        alpha_int = round(layer_a * 255)
        if alpha_int <= 0:
            continue
        actual_a = alpha_int / 255.0
        cum = cum + actual_a * (1.0 - cum)
        painter.setBrush(QColor(r, g, b, alpha_int))
        rad = radius + d * 0.5 if radius > 0 else min(d * 0.45, blur * 0.45)
        painter.drawRoundedRect(base_rect.adjusted(-d, -d, d, d), rad, rad)
    painter.restore()


class DrawingMixin:
    """Pinta la hoja y dice qué hay dibujado bajo un punto (margen, marca de subtítulo, título oculto)."""

    def paint_anchors(self, painter, area):
        """# en el margen de cada párrafo con id y junto a cada ancla vacía (<a id="x"></a>) que se ve."""
        doc = self.document()
        ink = QColor(self.palette().color(QPalette.ColorRole.PlaceholderText))
        painter.setPen(ink)
        font = QFont(self.font())
        font.setPointSizeF(max(6.0, font.pointSizeF() * 0.7))
        painter.setFont(font)
        has_id = re.compile(r"\sid\s*=")
        x = doc.documentMargin() - 18 - self.horizontalScrollBar().value()
        block = self.cursorForPosition(QPoint(0, max(0, area.top()))).block()
        while block.isValid():
            top = self.cursorRect(QTextCursor(block))
            if top.top() > area.bottom():
                break
            if has_id.search(block.blockFormat().property(OPENING) or ""):
                painter.drawText(QPoint(round(x), top.bottom() - 2), "#")
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                void = fragment.charFormat().property(VOID)
                if not void or not has_id.search(void):
                    continue
                for n, ch in enumerate(fragment.text()):
                    if ch == VOID_CHAR:
                        at = QTextCursor(doc)
                        at.setPosition(fragment.position() + n)
                        box = self.cursorRect(at)
                        painter.drawText(QPoint(box.left() - 3, box.top() + 2), "#")
            block = block.next()

    def scrollContentsBy(self, dx, dy):
        """Al desplazarse Qt mueve lo ya pintado y solo dibuja la franja nueva: si la maquetación cambió entre
        tanto (salto a un párrafo lejano en un capítulo largo), quedaban restos y huecos. Se pinta todo."""
        super().scrollContentsBy(dx, dy)
        self.viewport().update()

    def changeEvent(self, event):
        """Un cambio de letra o de estilo (tema, pantalla completa, un menú que se repinta) hace que Qt maquete la
        hoja otra vez, a trozos. Si antes de acabar llega un cambio de unos párrafos (el subrayado del corrector),
        Qt da la maquetación por terminada y los que faltaban se quedan sin líneas: huecos con el texto «debajo»
        hasta cambiar el ancho de la hoja (Nageki 1, epílogo: 61 párrafos de 110). Se maqueta entera al momento."""
        super().changeEvent(event)
        self.settle_shown()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.settle_shown()  # otro ancho, otra maquetación: entera, no a trozos

    def showEvent(self, event):
        super().showEvent(event)
        self.settle_shown()

    def settle_shown(self):
        """settle, solo con la hoja a la vista: al crear el editor llegaban 34 cambios de estilo y de tamaño y cada uno
        maquetaba el capítulo entero (0,1 s de la apertura); al mostrarse se maqueta una vez con su ancho de verdad."""
        if self.isVisible():
            settle(self.document())
            self.viewport().update()

    def content(self):
        return dump(self.document())

    def set_bars(self, blocks, color):
        """Barrita en el margen izquierdo junto a cada párrafo de blocks, como el control de cambios de Word: no
        tapa el texto ni parece una selección."""
        self.bars, self.bar_color = list(blocks), QColor(color)
        self.viewport().update()

    def set_flags(self, blocks, color):
        """Bandera en el margen izquierdo de cada bloque marcado «por revisar»: más a la izquierda que la barrita
        de cambios, para que se vean las dos."""
        self.flags, self.flag_color = list(blocks), QColor(color)
        self.viewport().update()

    def diagnose(self, folder):
        """Guarda en folder lo que hay en la pantalla, lo que la hoja pinta en memoria y su maquetación: los huecos
        de la hoja (párrafos que no se ven hasta cambiar su ancho) no se han podido reproducir fuera de la pantalla
        del usuario. Devuelve la carpeta."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        window, view, doc = self.window(), self.viewport(), self.document()
        window.screen().grabWindow(window.winId()).save(str(folder / "pantalla.png"))
        view.grab().save(str(folder / "memoria.png"))
        bar, layout = self.verticalScrollBar(), doc.documentLayout()
        out = [f"hoja {self.geometry().getRect()} vista {view.geometry().getRect()} visible {view.isVisible()} "
               f"repinta {view.updatesEnabled()} ventana {window.windowState()} escala {view.devicePixelRatioF()}",
               f"desplazamiento {bar.value()} de {bar.maximum()} · documento {doc.size().toTuple()} ancho "
               f"{doc.textWidth()} párrafos {doc.blockCount()}", "repintados (zona, desplazamiento):"]
        out += [f"  {rect} {scroll}" for rect, scroll in self.paints]
        out.append("párrafos (y, alto, líneas, y del texto, principio):")
        block = doc.firstBlock()
        while block.isValid():
            box = layout.blockBoundingRect(block)
            out.append(f"  {box.top():.0f} {box.height():.0f} {block.layout().lineCount()} "
                       f"{block.layout().position().y():.0f} {block.text()[:25]!r}")
            block = block.next()
        (folder / "hoja.txt").write_text("\n".join(out), encoding="utf-8")
        return folder

    def paintEvent(self, event):
        self.paints.append((event.rect().getRect(), self.verticalScrollBar().value()))
        doc = self.document()
        dx, dy = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
        under = QPainter(self.viewport())
        self.paint_headings(under, doc, dx, dy, event.rect(), under=True)
        self.paint_frames(under, doc, dx, dy, event.rect(), under=True)
        self.paint_table_glows(under, doc, dx, dy, event.rect())
        under.end()
        if self.look.changes and self.bars:  # «Mostrar cambios»: el párrafo cambiado, de fondo verde claro (GitHub)
            under = QPainter(self.viewport())
            tint = QColor(self.look.changes)
            tint.setAlpha(tint.alpha() // 3)
            for block in self.bars:
                if block.isValid() and block.document() is doc:
                    text = block.layout().boundingRect().translated(block.layout().position())
                    left, wide = self.band_x(block)
                    band = QRectF(left - dx, text.top() - 2 - dy, wide, text.height() + 4)
                    if band.intersects(QRectF(event.rect())):
                        under.fillRect(band, tint)
            under.end()
        if self.mark_current:  # debajo del texto: antes de que QTextEdit lo pinte
            band = self.current_band().translated(-dx, -dy)
            under = QPainter(self.viewport())
            under.setRenderHint(QPainter.RenderHint.Antialiasing)
            under.setPen(Qt.PenStyle.NoPen)
            tint = QColor(QApplication.palette().color(QPalette.ColorRole.Highlight))
            tint.setAlpha(26)
            under.setBrush(tint)
            under.drawRoundedRect(band, 4, 4)
            under.end()
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        layout = doc.documentLayout()
        self.paint_headings(painter, doc, dx, dy, event.rect(), under=False)
        self.paint_frames(painter, doc, dx, dy, event.rect(), under=False)
        self.paint_column_drag(painter)
        if self.marks:
            self.paint_anchors(painter, event.rect())
        if self.look.changes and self.look.removed:
            paint_removed(self, painter, self.look.removed)
        if self.look.changes:  # la ilustración o el separador puestos: recuadrados de verde, como lo quitado de rojo
            painter.setPen(QPen(self.bar_color, 3))
            for block in self.bars:
                if block.isValid() and block.document() is doc and objects_of(block):
                    for box in object_boxes(block):
                        painter.drawRect(box.translated(-dx, -dy).adjusted(-2, -2, 2, 2))
        for block in self.flags:
            if block.isValid() and block.document() is doc:
                top = layout.blockBoundingRect(block).top() + block.blockFormat().topMargin() - dy
                painter.fillRect(QRectF(2 - dx, top, 1.5, 12), self.flag_color)  # el asta y el paño
                painter.fillRect(QRectF(3.5 - dx, top, 6, 6), self.flag_color)
        x = doc.documentMargin() / 2 - 1.5 - dx
        for block in self.bars:
            if block.isValid() and block.document() is doc:
                box = layout.blockBoundingRect(block)
                top = box.top() + block.blockFormat().topMargin() - dy
                height = box.height() - block.blockFormat().topMargin() - block.blockFormat().bottomMargin()
                painter.fillRect(QRectF(x, top, 3, max(height, 4)), self.bar_color)
        self.paint_subtitle_marks(painter, layout, dx, dy, QRectF(event.rect()))
        painter.end()

    def paint_subtitle_marks(self, painter, layout, dx, dy, area):
        """§ en el margen izquierdo de cada separador que es subtítulo del índice, y ⊘ en el de cada título que no se
        ve como texto (oculto o dibujado); su nombre va en el tooltip (una etiqueta en la hoja tapaba el cursor)."""
        doc = self.document()
        font = label_font(self.font())
        font.setBold(True)
        painter.save()
        painter.setFont(font)
        sub_ink = QColor(self.tags.get("subheading", theme.EDITOR[self.is_dark()]["subheading"])["foreground"])
        hidden_ink = QApplication.palette().color(QPalette.ColorRole.PlaceholderText)  # tenue, como lo que no se ve
        hidden_font = QFont(self.font())  # ⊘ en la letra de etiqueta quedaba en un punto
        hidden_font.setPointSizeF(hidden_font.pointSizeF() * 1.2)
        x = doc.documentMargin() - 22 - dx  # la columna del # de las anclas
        # desde el primer párrafo a la vista, no desde el principio: el cursor que parpadea repinta cada medio segundo
        block = self.cursorForPosition(QPoint(0, max(0, int(area.top())))).block()
        while block.isValid():
            box = layout.blockBoundingRect(block)
            if box.top() - dy > area.bottom():
                break
            mark = (SUBTITLE_MARK if block.blockFormat().property(SCENE_TITLE)
                    else HIDDEN_MARK if hidden_title(block) else "")
            if mark and box.bottom() - dy >= area.top():
                # a la altura del texto, sin márgenes; sin TextDontClip, en un título se cortaba por abajo
                text = block.layout().boundingRect().translated(block.layout().position())
                painter.setPen(sub_ink if mark == SUBTITLE_MARK else hidden_ink)
                painter.setFont(font if mark == SUBTITLE_MARK else hidden_font)
                painter.drawText(QRectF(x, text.top() - dy, 16, max(text.height(), 4)),
                                 Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip, mark)
            block = block.next()
        painter.restore()

    def margin_block(self, point):
        """Párrafo a la altura de point (del viewport) si point cae en el margen izquierdo; si no, None."""
        if point.x() > self.document().documentMargin() - self.horizontalScrollBar().value():
            return None
        return self.cursorForPosition(QPoint(int(self.document().documentMargin()), point.y())).block()

    def subtitle_at(self, point):
        """Nombre del subtítulo si point (del viewport) cae sobre su § del margen; si no, ""."""
        block = self.margin_block(point)
        return block.blockFormat().property(SCENE_TITLE) or "" if block else ""

    def hidden_title_at(self, point):
        """Aviso del título oculto o dibujado si point (del viewport) cae sobre su ⊘ del margen; si no, ""."""
        block = self.margin_block(point)
        found = hidden_title(block) if block else None
        if not found:
            return ""
        kind, name = found
        return (f"Título oculto: «{name}». Sale en el índice y lo leen los lectores de voz, pero no se ve en la página"
                if kind == "oculto" else
                f"Título dibujado: «{name}». En la página se ve el dibujo; el texto va en el índice y en su descripción")

    def current_band(self):
        """Rectángulo (del documento) de la banda del párrafo del cursor: a lo ancho de la hoja o, en una tabla, solo
        su celda."""
        doc, block = self.document(), self.textCursor().block()
        table = table_of(block)
        if table is not None:
            pad = TABLE_PAD / 2
            return cell_box(table.cellAt(block.position())).adjusted(-pad, -pad, pad, pad)
        text = block.layout().boundingRect().translated(block.layout().position())  # el texto, sin márgenes
        left, wide = self.band_x(block)
        return QRectF(left, text.top() - 3, wide, text.height() + 6)

    def band_x(self, block):
        """(izquierda, ancho) de la banda de un párrafo: a lo ancho de la hoja o, en un recuadro o título con
        estilo EPUB, dentro de su borde (a lo ancho se salía por los lados del recuadro)."""
        doc = self.document()
        margin = doc.documentMargin()
        width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
        bf = block.blockFormat()
        if bf.property(FRAMED):
            return margin + 5, width - 2 * margin - 10  # el rectángulo de paint_frames, 3 px por dentro
        if (self.heading_style and not doc.property("toc_sheet") and bf.property(HEADING)
                and not bf.property(BOOK_LOOK) and bf.property(LEVEL) in (None, "Capítulo")
                and not objects_of(block) and not hidden_title(block)):
            h1 = self.heading_style["h1"]
            if any(h1["borders"].values()) or h1["bg"]:
                inset = 6 if (h1["borders"]["left"] or h1["borders"]["right"]) else 0
                return margin + inset, max(0.0, width - 2 * margin - 2 * inset)
        return margin - 10, width - 2 * margin + 20

    def paint_headings(self, painter, doc, dx, dy, area, under=False):
        """Pinta los fondos, bordes, líneas y adornos (::after) de los títulos de capítulo según el estilo EPUB."""
        if not self.heading_style or doc.property("toc_sheet"):
            return
        h1 = self.heading_style["h1"]
        after = self.heading_style["after"]
        borders = h1["borders"]
        if under and not h1["bg"]:
            return
        if not under and not any(borders.values()) and not after["kind"]:
            return
        width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
        margin = doc.documentMargin()
        base_pt = self.font().pointSizeF() or float(FONT_SIZE)
        base_px = base_pt * 1.33
        pad_t, _, pad_b, _ = (v * base_px for v in h1["padding"])
        dark = self.is_dark()
        fallback = QColor(theme.colors(dark)["muted"])
        area_f = QRectF(area)
        block = doc.firstBlock()
        while block.isValid():
            bf = block.blockFormat()
            if (bf.property(HEADING) and not bf.property(BOOK_LOOK)
                    and bf.property(LEVEL) in (None, "Capítulo")
                    and not objects_of(block) and not hidden_title(block)):
                lay = block.layout()
                text_rect = lay.boundingRect().translated(lay.position())
                rect = QRectF(margin - dx, text_rect.top() - pad_t - dy,
                              max(0.0, width - 2 * margin), text_rect.height() + pad_t + pad_b)
                if rect.adjusted(-4, -4, 4, base_px * 3).intersects(area_f):
                    painter.save()
                    if under:
                        bg = resolve_heading_color(h1["bg"], None, dark, is_decoration=True)
                        if bg is not None:
                            painter.fillRect(rect, bg)
                    else:
                        top_b, right_b, bot_b, left_b = (borders["top"], borders["right"],
                                                         borders["bottom"], borders["left"])
                        all_same = top_b is not None and top_b == right_b == bot_b == left_b
                        if all_same:
                            bw, bstyle, bcol = top_b
                            col = resolve_heading_color(bcol, fallback, dark, is_decoration=True)
                            painter.setBrush(Qt.BrushStyle.NoBrush)
                            if bstyle == "double":
                                painter.setPen(QPen(col, 1))
                                for inset in (0.5, 3.5):
                                    painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))
                            else:
                                painter.setPen(QPen(col, max(1.0, bw), _DASHES.get(bstyle, Qt.PenStyle.SolidLine)))
                                half = max(1.0, bw) / 2.0
                                painter.drawRect(rect.adjusted(half, half, -half, -half))
                        else:
                            for side, spec in borders.items():
                                if spec is None:
                                    continue
                                bw, bstyle, bcol = spec
                                col = resolve_heading_color(bcol, fallback, dark, is_decoration=True)
                                t = max(1.0, bw)
                                if side == "top":
                                    if bstyle == "double":
                                        painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 1), col)
                                        painter.fillRect(QRectF(rect.left(), rect.top() + 3, rect.width(), 1), col)
                                    else:
                                        _paint_edge(painter, QRectF(rect.left(), rect.top(), rect.width(), t), col, bstyle)
                                elif side == "bottom":
                                    if bstyle == "double":
                                        painter.fillRect(QRectF(rect.left(), rect.bottom() - 1, rect.width(), 1), col)
                                        painter.fillRect(QRectF(rect.left(), rect.bottom() - 4, rect.width(), 1), col)
                                    else:
                                        _paint_edge(painter, QRectF(rect.left(), rect.bottom() - t, rect.width(), t), col, bstyle)
                                elif side == "left":
                                    _paint_edge(painter, QRectF(rect.left(), rect.top(), t, rect.height()), col, bstyle)
                                elif side == "right":
                                    _paint_edge(painter, QRectF(rect.right() - t, rect.top(), t, rect.height()), col, bstyle)
                        if after["kind"] == "line" and after["border"]:
                            bw, bstyle, bcol = after["border"]
                            col = resolve_heading_color(bcol, fallback, dark, is_decoration=True)
                            lw = rect.width() * after["width_frac"]
                            lx = (rect.left() if after["align"] == "left"
                                  else rect.right() - lw if after["align"] == "right"
                                  else rect.left() + (rect.width() - lw) / 2.0)
                            ly = rect.bottom() + after["margin_top_em"] * base_px
                            _paint_edge(painter, QRectF(lx, ly, lw, max(1.0, bw)), col, bstyle)
                        elif after["kind"] == "text" and after["text"]:
                            col = resolve_heading_color(after["color"], fallback, dark, is_decoration=True)
                            font = QFont(self.font())
                            # Los adornos (❖, ✦, ❧, ◆, ·) necesitan una fuente con símbolos Unicode: Eagle Lake o Georgia no los traen
                            font.setFamilies(["Segoe UI Symbol", "Segoe UI", *h1["families"]])
                            pt = max(7.0, base_pt * h1["size_em"] * after["size_em"])
                            font.setPointSizeF(pt)
                            font.setWeight(QFont.Weight.Normal)
                            if after["letter_spacing"]:
                                font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing,
                                                      after["letter_spacing"] * pt * 1.15)
                            painter.setFont(font)
                            painter.setPen(col)
                            align_flag = {"left": Qt.AlignmentFlag.AlignLeft,
                                          "right": Qt.AlignmentFlag.AlignRight}.get(h1["align"],
                                                                                    Qt.AlignmentFlag.AlignHCenter)
                            ly = rect.bottom() + after["margin_top_em"] * base_px
                            lh = max(14.0, QFontMetricsF(font).height())
                            painter.drawText(QRectF(rect.left(), ly, rect.width(), lh),
                                             align_flag | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextDontClip,
                                             after["text"])
                    painter.restore()
            # Lo de más abajo no se ve. En una tabla no se corta: la celda de al lado puede empezar más arriba
            if block.layout().position().y() - pad_t - dy > area_f.bottom() + 4 and table_of(block) is None:
                break
            block = block.next()

    def paint_frames(self, painter, doc, dx, dy, area, under=False):
        """Cada grupo de párrafos seguidos en recuadro, con el aspecto de su tipo en el EPUB (juego, carta, nota,
        cita o sencillo). under=True pinta fondos y brillo antes del texto; under=False, los bordes encima."""
        width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
        margin, gap, palette = doc.documentMargin(), FRAME_PAD / 2, theme.frame_colors(self.is_dark())

        def draw(top, bottom, kind, look):
            actual = kind or ("juego" if self.box_style == "Pantalla de juego" else "")
            # look: el estilo del recuadro (borde y colores elegidos); cada color elegido pisa el del tipo
            border, chosen = convert.style_border(look), convert.style_colors(look)
            style = {**palette.get(actual, palette[""]), **{key: chosen[name] for name, key in
                                                             (("fondo", "bg"), ("borde", "border"), ("brillo", "glow"))
                                                             if chosen.get(name, "none") != "none"}}
            if border in ("simple", "redondeado") and "borde" not in chosen:
                style["border"] = palette[""]["border"]
            rect = QRectF(margin + 2 - dx, top - dy, width - 2 * margin - 4, bottom - top)
            radius = {"redondeado": 8, "simple": 0}.get(border, {"juego": 5, "carta": 3}.get(actual, 0))
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, under or bool(radius))
            if under:
                # brillo: el de la Pantalla de juego (sin-borde lo quita) o el elegido, en cualquier tipo
                glow = chosen.get("brillo")  # "none": «sin brillo»
                if (glow != "none" and (glow or (actual == "juego" and border != "sin-borde"))
                        and not _glow_obscured(rect, radius, QRectF(area))):
                    paint_glow(painter, rect, style["glow"], radius=radius, blur=10.0, spread=1.0)
                if "bg" in style:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(style["bg"]))
                    painter.drawRoundedRect(rect, radius, radius)
            else:
                ink = QColor(style.get("border", palette[""]["border"]))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                if border == "sin-borde":
                    pass  # solo el fondo, sin trazo (normal sin borde = nada)
                elif border in ("simple", "redondeado") or (actual == "carta"):
                    painter.setPen(ink)
                    painter.drawRoundedRect(rect, radius, radius)
                elif actual == "nota":
                    painter.fillRect(QRectF(rect.left(), rect.top(), 4, rect.height()), ink)
                elif actual == "cita":
                    painter.setPen(ink)
                    painter.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.top()))
                    painter.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom()))
                elif actual == "":
                    painter.setPen(ink)
                    for inset in (0, 3):
                        painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))
            painter.restore()

        block, top, bottom, kind, border = doc.firstBlock(), None, None, None, None
        while block.isValid():
            text = block.layout()
            y = text.position().y()
            bf = block.blockFormat()
            framed = bf.property(FRAMED)
            b_kind, b_border = bf.property(FRAME_KIND) or "", bf.property(FRAME_BORDER) or ""
            if top is not None and (not framed or (b_kind, b_border) != (kind, border)):
                draw(top, bottom, kind, border)  # acaba el recuadro: ya no va en uno, o cambia de tipo o borde
                top = None
            if framed:
                if top is None:
                    top, kind, border = y - gap, b_kind, b_border
                bottom = y + text.boundingRect().height() + gap
            if y - dy > area.bottom():  # lo de más abajo no se ve: el recuadro abierto sigue fuera de la vista
                break
            block = block.next()
        if top is not None:
            draw(top, bottom if not block.isValid() else max(bottom, area.bottom() + dy + 10), kind, border)

    def paint_table_glows(self, painter, doc, dx, dy, area):
        """Resplandor difuminado exterior (box-shadow / brillo) de cada tabla visible en la hoja."""
        area_f = QRectF(area)
        for frame in doc.rootFrame().childFrames():
            if not isinstance(frame, QTextTable):
                continue
            shadows, radius = table_glow(frame)
            if not shadows:
                continue
            rect = table_outer_rect(frame).translated(-dx, -dy)
            if _glow_obscured(rect, radius, area_f):
                continue
            max_reach = max(max(0.0, sp) + bl * 1.2 + max(abs(ox), abs(oy)) for ox, oy, bl, sp, _ in shadows)
            if not rect.adjusted(-max_reach - 2, -max_reach - 2, max_reach + 2, max_reach + 2).intersects(area_f):
                continue
            for ox, oy, bl, sp, col in reversed(shadows):
                paint_glow(painter, rect, col, radius=radius, blur=bl, spread=sp, offset_x=ox, offset_y=oy)
