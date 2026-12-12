"""Widgets y bloques auxiliares del diálogo «Editar tabla»: casilla enriquecida, vista previa y panel de bordes."""

import math
import re

import shiboken6
from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import (
    QAbstractTextDocumentLayout,
    QBrush,
    QColor,
    QPainter,
    QPalette,
    QTextBlockFormat,
    QTextCursor,
    QTextDocument,
    QTextLength,
    QTextOption,
    QTextTable,
)
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QApplication,
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt.qtk import after
from lnc.qt.qtk import button as _button, label as _label, row as _row
from . import frames, rich_inline, table_borders


class RichCell(QStyledItemDelegate):
    """Pinta cada casilla con su formato enriquecido, calcula su altura real sin recortar texto y abre un editor
    enriquecido (sin mostrar código HTML) al editar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = None

    def active_editor(self):
        return self._active if self._active is not None and shiboken6.isValid(self._active) else None

    @staticmethod
    def _text_insets(option):
        """Relleno horizontal y vertical efectivo (QSS de QTableWidget::item + margen de foco) que aplica paint()."""
        widget = option.widget
        style = widget.style() if widget is not None else QApplication.style()
        probe = QStyleOptionViewItem(option)
        probe.text = ""
        probe.rect = QRect(0, 0, 400, 400)
        sub = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, probe, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, widget) + 1
        h_inset = max(0, 400 - sub.width()) + 2 * margin
        v_inset = max(0, 400 - sub.height()) + 6  # los +3/-3 de box.adjust en paint()
        return h_inset, v_inset

    @staticmethod
    def _cell_bg_and_ink(option, index, selected=False):
        """Color de fondo real de la casilla y tinta de contraste adecuada."""
        if selected:
            return (option.palette.color(QPalette.ColorRole.Highlight),
                    option.palette.color(QPalette.ColorRole.HighlightedText))
        bg = index.data(Qt.ItemDataRole.BackgroundRole)
        bg_c = bg.color() if isinstance(bg, QBrush) else (bg if isinstance(bg, QColor) else QColor())
        if bg_c.isValid() and bg_c.alpha() > 0:
            lum = 0.299 * bg_c.red() + 0.587 * bg_c.green() + 0.114 * bg_c.blue()
            return bg_c, QColor("#1a1a1a") if lum >= 150 else QColor("#ececec")
        alt = bool(option.features & QStyleOptionViewItem.ViewItemFeature.Alternate)
        role = QPalette.ColorRole.AlternateBase if alt else QPalette.ColorRole.Base
        return option.palette.color(role), option.palette.color(QPalette.ColorRole.Text)

    @staticmethod
    def _build_doc(text, font, alignment, width, bg_color=None):
        doc = QTextDocument()
        doc.setDefaultFont(font)
        doc.setDocumentMargin(0)
        text_opt = QTextOption(alignment & Qt.AlignmentFlag.AlignHorizontal_Mask)
        text_opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(text_opt)
        rich_inline.load_markup_doc(doc, [text], bg_color=bg_color)
        doc.setTextWidth(max(40, width))
        return doc

    def sizeHint(self, option, index):
        text = index.data() or ""
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        widget = option.widget
        width = option.rect.width()
        if isinstance(widget, QTableWidget):
            r, c = index.row(), index.column()
            span = max(1, widget.columnSpan(r, c))
            width = sum(widget.columnWidth(cc) for cc in range(c, min(c + span, widget.columnCount())))
        if width <= 0:
            width = 160
        h_inset, v_inset = self._text_insets(option)
        doc = self._build_doc(text, option.font, option.displayAlignment, max(40, width - h_inset))
        return QSize(int(doc.idealWidth()) + h_inset + 2, max(28, math.ceil(doc.size().height()) + v_inset + 4))

    def paint(self, painter, option, index):
        text = index.data() or ""
        if not text:
            return super().paint(painter, option, index)
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        option.text = ""
        style = option.widget.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, option.widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, option.widget) + 1  # el de Qt
        box.adjust(margin, 3, -margin, -3)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        bg_c, ink = self._cell_bg_and_ink(option, index, selected=selected)
        doc = self._build_doc(text, option.font, option.displayAlignment, box.width(), bg_color=bg_c)
        v = option.displayAlignment & Qt.AlignmentFlag.AlignVertical_Mask
        top = box.top() + {Qt.AlignmentFlag.AlignVCenter: (box.height() - doc.size().height()) / 2,
                           Qt.AlignmentFlag.AlignBottom: box.height() - doc.size().height()}.get(v, 0)
        context = QAbstractTextDocumentLayout.PaintContext()
        context.palette.setColor(QPalette.ColorRole.Text, ink)
        painter.save()
        painter.translate(box.left(), max(top, box.top()))
        painter.setClipRect(0, 0, box.width(), box.height())
        doc.documentLayout().draw(painter, context)
        painter.restore()

    def _finish_editor(self, ed, action):
        if not shiboken6.isValid(ed) or getattr(ed, "_finished", False):
            return
        ed._finished = True
        if action == "cancel":
            self.closeEditor.emit(ed, QAbstractItemDelegate.EndEditHint.RevertModelCache)
            return
        self.commitData.emit(ed)
        hint = {
            "next": QAbstractItemDelegate.EndEditHint.EditNextItem,
            "prev": QAbstractItemDelegate.EndEditHint.EditPreviousItem,
        }.get(action, QAbstractItemDelegate.EndEditHint.NoHint)
        self.closeEditor.emit(ed, hint)

    def createEditor(self, parent, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        bg_c, ink = self._cell_bg_and_ink(option, index, selected=False)
        acc = option.palette.color(QPalette.ColorRole.Highlight).name()
        sel_ink = option.palette.color(QPalette.ColorRole.HighlightedText).name()
        ed = rich_inline.RichInlineEdit(parent, single_cell=True, bg_color=bg_c)
        ed.setFont(option.font)
        ed.setStyleSheet(
            f"QTextEdit {{ background: {bg_c.name()}; color: {ink.name()}; border: 1px solid {acc}; "
            f"padding: 3px 6px; selection-background-color: {acc}; selection-color: {sel_ink}; }}"
        )
        ed._cell_pos = (index.row(), index.column())
        ed._h_align = option.displayAlignment & Qt.AlignmentFlag.AlignHorizontal_Mask
        ed._v_inset = self._text_insets(option)[1]
        self._active = ed
        ed.destroyed.connect(lambda *_: setattr(self, "_active", None) if self._active is ed else None)
        ed.commit_requested.connect(lambda action, w=ed: self._finish_editor(w, action))

        def grow():
            table = self.parent()
            if not isinstance(table, QTableWidget) or not shiboken6.isValid(ed) or not shiboken6.isValid(table):
                return
            r, c = ed._cell_pos
            if r >= table.rowCount() or c >= table.columnCount():
                return
            ed.document().setTextWidth(max(40, ed.viewport().width()))
            needed = max(28, math.ceil(ed.document().size().height()) + ed._v_inset + 4)
            rs = max(1, table.rowSpan(r, c))
            cur_sum = sum(table.rowHeight(rr) for rr in range(r, min(r + rs, table.rowCount())))
            if needed > cur_sum:
                extra = math.ceil((needed - cur_sum) / rs)
                for rr in range(r, min(r + rs, table.rowCount())):
                    table.setRowHeight(rr, table.rowHeight(rr) + extra)
                rect = table.visualRect(table.model().index(r, c))
                if rect.isValid():
                    ed.setGeometry(rect)

        ed.document().contentsChanged.connect(grow)
        return ed

    def setEditorData(self, editor_widget, index):
        if not isinstance(editor_widget, rich_inline.RichInlineEdit):
            return super().setEditorData(editor_widget, index)
        text = index.data() or ""
        editor_widget.set_markup(text)
        h_align = getattr(editor_widget, "_h_align", Qt.AlignmentFlag.AlignLeft)
        bf = QTextBlockFormat()
        bf.setAlignment(h_align)
        cur = QTextCursor(editor_widget.document())
        cur.select(QTextCursor.SelectionType.Document)
        cur.mergeBlockFormat(bf)
        editor_widget.selectAll()

    def setModelData(self, editor_widget, model, index):
        if not isinstance(editor_widget, rich_inline.RichInlineEdit):
            return super().setModelData(editor_widget, model, index)
        model.setData(index, editor_widget.markup(), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor_widget, option, index):
        editor_widget.setGeometry(option.rect)

    def eventFilter(self, editor_widget, event):
        if isinstance(editor_widget, rich_inline.RichInlineEdit) and event.type() == QEvent.Type.KeyPress:
            return False  # RichInlineEdit gestiona Intro, Mayús+Intro, Tab, Esc y Ctrl+B/I directamente
        return super().eventFilter(editor_widget, event)


class _TablePreview(QTextBrowser):
    """Vista previa de la tabla con resplandor exterior (brillo) fiel al EPUB."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._glow = None

    def set_glow(self, color):
        col = QColor(color) if color and color != "none" else QColor()
        self._glow = col if col.isValid() and col.alpha() > 0 else None
        self.viewport().update()

    def paintEvent(self, event):
        if self._glow is not None:
            table = next((f for f in self.document().rootFrame().childFrames() if isinstance(f, QTextTable)), None)
            if table is not None:
                dx, dy = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
                rect = editor.table_outer_rect(table).translated(-dx, -dy)
                under = QPainter(self.viewport())
                editor.paint_glow(under, rect, self._glow, radius=0.0, blur=10.0, spread=1.0)
                under.end()
        super().paintEvent(event)


def open_swatch_menu(win, app, on_pick, allow_none=False, title="Color", current=None):
    """Menú desplegable de paleta compartida (colores recientes, fijos y «Más colores…»)."""
    menu = QMenu(win)
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    menu.addAction(frames.swatch(None), "Sin color propio", lambda: on_pick(None))
    if allow_none:
        menu.addAction("Sin brillo", lambda: on_pick("none"))
    box = QWidget()
    g = QGridLayout(box)
    g.setContentsMargins(8, 4, 8, 4)
    g.setSpacing(3)
    saved = frames.saved_palette(app)
    palette = saved + [c for c in frames.SWATCHES if c not in saved]
    for i, col in enumerate(palette):
        b = QToolButton(box)
        b.setIcon(frames.swatch(col, 18))
        b.setAutoRaise(True)
        b.setToolTip(col)
        b.clicked.connect(lambda _=False, c=col: (menu.close(), on_pick(c)))
        g.addWidget(b, i // 8, i % 8)
    holder = QWidgetAction(menu)
    holder.setDefaultWidget(box)
    menu.addAction(holder)
    menu.addSeparator()

    def more():
        if not shiboken6.isValid(win):
            return
        dlg = QColorDialog(QColor(current if current and current != "none" else "#ffffff"), win)
        dlg.setWindowTitle(title)
        if dlg.exec():
            on_pick(dlg.currentColor().name())

    menu.addAction("Más colores…", lambda: after(0, more))
    return menu


def render_table_preview(preview, context, rows, cols, chosen, table_style):
    """Dibuja la tabla en el _TablePreview con los párrafos vecinos, anchos reales y brillo exterior."""
    column_widths = convert.col_widths(chosen, cols) or [100 / cols] * cols
    game = table_style == "juego"
    tcolors = convert.table_colors(chosen)
    border = tcolors.get("borde") or ("#00219b" if game else "#888888")
    bstyle_css = {"borde-doble": "double", "borde-punteado": "dotted",
                  "borde-discontinuo": "dashed"}.get(convert.table_border_style(chosen), "solid")
    bwidth = 3 if bstyle_css == "double" else 1
    ink = tcolors.get("texto") or ("#ffffff" if game else "")
    font = (f"color: {ink}; " if ink else "") + ("font-size: 85%; " if table_style == "compacta" else "")
    table_bg = tcolors.get("fondo", "")
    w_pct = convert.table_width(chosen)
    pos = convert.table_pos(chosen)
    align_attr = ' align="center"' if w_pct < 100 and pos == "pos-centro" else (
        ' align="right"' if w_pct < 100 and pos == "pos-derecha" else "")

    def qt_row(part):
        row = re.search(r"<tr\b[^>]*>.*?</tr>", part, re.S)[0]
        striped = row.startswith('<tr class="par">')

        def cell(m):
            # Qt necesita «none» para suprimir un lado del borde.
            style = re.sub(r"border-(\w+): 0", r"border-\1-style: none", m[3] or "")
            own_bg = re.search(r"background-color:\s*(#[0-9a-fA-F]{6})", style)
            if own_bg:
                shade = own_bg[1]
            elif table_bg:
                shade = table_bg
            elif game:
                shade = "#001248" if m[1] == "th" else "#000000"
            else:
                shade = "#ebebeb" if m[1] == "th" else "#f6f6f6" if striped else ""
            shade = f' bgcolor="{shade}"' if shade else ""
            return f'<{m[1]}{m[2] or ""}{shade} style="border: {bwidth}px {bstyle_css} {border}; {font}{style}">'

        return re.sub(r'<(t[dh])((?: (?:colspan|rowspan)="\d+")*)(?: style="([^"]*)")?>', cell, row)

    cells = "".join(qt_row(part) for part in convert.table_parts(rows))
    padding = 2 if table_style == "compacta" else 4
    body = (f'<table width="{w_pct}%"{align_attr} cellspacing="0" cellpadding="{padding}" '
            f'style="border-collapse: collapse">{cells}</table>')
    bar = preview.verticalScrollBar().value()
    preview.setHtml(f"<p>{context['before']}</p>" * bool(context["before"]) + body
                    + f"<p>{context['after']}</p>" * bool(context["after"]))
    # Qt reparte por igual el ancho de una celda unida al importar el HTML.
    table = next((frame for frame in preview.document().rootFrame().childFrames() if isinstance(frame, QTextTable)), None)
    if table is not None:
        fmt = table.format()
        fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, width) for width in column_widths])
        table.setFormat(fmt)
    preview.set_glow(tcolors.get("brillo"))
    preview.verticalScrollBar().setValue(bar)


def fit_grid_rows(grid, delegate, rectangles):
    """Ajusta la altura de cada fila al texto real de sus celdas (incluidas varias líneas y celdas unidas)."""
    if not shiboken6.isValid(grid) or grid.rowCount() == 0:
        return
    n_rows = grid.rowCount()
    heights_px = [28] * n_rows
    spans_v = []
    opt = QStyleOptionViewItem()
    opt.widget = grid
    opt.font = grid.font()
    for r, c, rs, cs in rectangles:
        idx = grid.model().index(r, c)
        h = delegate.sizeHint(opt, idx).height()
        if rs == 1:
            heights_px[r] = max(heights_px[r], h)
        else:
            spans_v.append((r, rs, h))
    for r, rs, h in spans_v:
        cur_sum = sum(heights_px[r:r + rs])
        if h > cur_sum:
            extra = math.ceil((h - cur_sum) / rs)
            for rr in range(r, min(r + rs, n_rows)):
                heights_px[rr] += extra
    for r, h in enumerate(heights_px):
        if grid.rowHeight(r) != h:
            grid.setRowHeight(r, h)


def snapshot_grid(grid, rectangles):
    """Captura dimensiones, uniones, celdas (texto, alineación, fondo, bordes propios) y celda actual."""
    r_cnt, c_cnt = grid.rowCount(), grid.columnCount()
    spans_snap = [(r, c, h, w) for r, c, h, w in rectangles if h > 1 or w > 1]
    cells_snap = []
    for r in range(r_cnt):
        row_snap = []
        for c in range(c_cnt):
            it = grid.item(r, c)
            if it is None:
                row_snap.append(("", int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop), "", {}))
            else:
                cb = it.data(table_borders.CELL_BORDER_ROLE) or {}
                cb_copy = {s: dict(v) for s, v in cb.items()} if isinstance(cb, dict) else {}
                row_snap.append((it.text(), int(it.textAlignment()), it.data(Qt.ItemDataRole.UserRole) or "", cb_copy))
        cells_snap.append(row_snap)
    return r_cnt, c_cnt, spans_snap, cells_snap, (grid.currentRow(), grid.currentColumn())


def restore_grid(grid, r_cnt, c_cnt, spans_snap, cells_snap, cur_rc):
    """Restaura las dimensiones, celdas, uniones y cursor de una instantánea en grid (con señales bloqueadas)."""
    grid.blockSignals(True)
    grid.clearSpans()
    grid.setRowCount(r_cnt)
    grid.setColumnCount(c_cnt)
    for r in range(r_cnt):
        for c in range(c_cnt):
            txt, al_int, bg_val, cb_val = cells_snap[r][c]
            it = QTableWidgetItem(txt)
            it.setTextAlignment(al_int)
            if bg_val:
                it.setData(Qt.ItemDataRole.UserRole, bg_val)
            if cb_val:
                it.setData(table_borders.CELL_BORDER_ROLE, {s: dict(v) for s, v in cb_val.items()})
            grid.setItem(r, c, it)
    for r, c, h, w in spans_snap:
        if r < r_cnt and c < c_cnt:
            grid.setSpan(r, c, h, w)
    cr = max(0, min(cur_rc[0], r_cnt - 1)) if r_cnt else 0
    cc = max(0, min(cur_rc[1], c_cnt - 1)) if c_cnt else 0
    grid.setCurrentCell(cr, cc)
    grid.blockSignals(False)


class TableBorderPanel:
    """Pestaña «Bordes» del diálogo de tabla (toda la tabla + celdas elegidas) con pincel pegajoso tras elegir trazo."""

    def __init__(self, win, app, grid, colors, borders, border_style_box, presets, *,
                 rectangles, selected_origins, options, chosen_colors, get_table_style,
                 clear_all, hist_group, schedule_redraw, start_scope=0):
        self._win = win
        self._app = app
        self._grid = grid
        self._rectangles = rectangles
        self._selected_origins = selected_origins
        self._options = options
        self._chosen_colors = chosen_colors
        self._get_table_style = get_table_style
        self._hist_group = hist_group
        self._schedule_redraw = schedule_redraw
        # False al abrir / tras restablecer: inspecciona el borde de cada celda al seleccionarla.
        # True en cuanto el usuario cambia trazo, grosor o color: conserva su pincel al ir pintando celdas sueltas.
        self._brush_custom = False

        self.scope = QButtonGroup(win)
        self._scope_table_btn = QPushButton("Toda la tabla", objectName="chip", checkable=True)
        self._scope_cells_btn = QPushButton("Celdas elegidas", objectName="chip", checkable=True)
        self._scope_table_btn.setToolTip("Cambia los bordes por defecto de toda la tabla")
        self._scope_cells_btn.setToolTip(
            "Edita bordes concretos (arriba, abajo, izquierda, derecha, interior) solo en las celdas elegidas"
        )
        self.scope.addButton(self._scope_table_btn, 0)
        self.scope.addButton(self._scope_cells_btn, 1)
        self._sel_label = _label("", "muted")
        self.clear_custom_btn = _button("Quitar bordes individuales", clear_all)
        self.clear_custom_btn.setToolTip("Borra los bordes puestos celda por celda y deja los de toda la tabla")

        self.style_box = QComboBox()
        for lbl, code in table_borders.CELL_BORDER_STYLES:
            self.style_box.addItem(lbl, code)
        self.style_box.setMinimumWidth(112)
        self.style_box.setToolTip("Tipo de trazo a aplicar al borde elegido")

        self.width_box = QComboBox()
        for w in range(1, 11):
            self.width_box.addItem(f"{w} px", w)
        self.width_box.setFixedWidth(74)
        self.width_box.setToolTip("Grosor del borde individual (1 a 10 px; el doble usa al menos 3 px)")

        self._color = {"val": ""}
        self.color_btn = QToolButton(win)
        self.color_btn.setText(" Color")
        self.color_btn.setIcon(frames.swatch(None))
        self.color_btn.setIconSize(QSize(14, 14))
        self.color_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.color_btn.setFixedHeight(28)
        self.color_btn.clicked.connect(lambda: open_swatch_menu(
            win, app, self.pick_color, title="Color del borde individual",
            current=self._color["val"] or self._base_border_color()
        ).exec(self.color_btn.mapToGlobal(self.color_btn.rect().bottomLeft())))
        self.paint_color_btn()

        self.style_box.currentIndexChanged.connect(lambda _: self._on_brush_style_changed())
        self.width_box.currentIndexChanged.connect(lambda _: self._mark_brush_custom())

        self.diagram = table_borders.BorderPreviewWidget(colors, win)
        self.diagram.edge_clicked.connect(lambda edge: self.apply(edge, toggle=True))
        self.edge_btns = {}
        edge_btn_qss = (
            f"QPushButton {{ padding: 0 6px; color: {colors['muted']}; }}"
            f"QPushButton:checked {{ background: {colors['sel']}; border-color: {colors['acc']}; color: {colors['ink']}; }}"
            f"QPushButton:checked:hover {{ background: {colors['hover']}; }}"
            f"QPushButton:disabled {{ color: {colors['hint']}; }}"
        )
        for edge_key, edge_lbl, edge_tip in (
            ("top", "Arriba", "Aplicar o quitar el borde superior de la selección"),
            ("bottom", "Abajo", "Aplicar o quitar el borde inferior de la selección"),
            ("left", "Izquierda", "Aplicar o quitar el borde izquierdo de la selección"),
            ("right", "Derecha", "Aplicar o quitar el borde derecho de la selección"),
            ("outer", "Exterior", "Aplicar o quitar los cuatro bordes exteriores de la selección"),
            ("inner_h", "Filas int.", "Aplicar o quitar los bordes horizontales interiores de la selección"),
            ("inner_v", "Cols. int.", "Aplicar o quitar los bordes verticales interiores de la selección"),
            ("all", "Todos", "Aplicar o quitar todos los bordes de las celdas seleccionadas"),
        ):
            eb = QPushButton(edge_lbl, win)
            eb.setCheckable(True)
            eb.setFixedHeight(26)
            eb.setStyleSheet(edge_btn_qss)
            eb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            eb.setToolTip(edge_tip)
            eb.clicked.connect(lambda _=False, e=edge_key: self.apply(e, toggle=True))
            self.edge_btns[edge_key] = eb
        self.reset_btn = _button("Restablecer", lambda: self.apply("reset"))
        self.reset_btn.setFixedSize(self.diagram.width(), 24)
        self.reset_btn.setStyleSheet("padding: 0 4px;")
        self.reset_btn.setToolTip("Devuelve las celdas seleccionadas al borde por defecto de la tabla")

        self.tab = QWidget()
        borders_col = QVBoxLayout(self.tab)
        borders_col.setContentsMargins(0, 8, 0, 2)
        borders_col.setSpacing(8)
        borders_col.addLayout(
            _row(_label("Aplicar a", "muted"), self._scope_table_btn, self._scope_cells_btn, 1, self._sel_label, spacing=6)
        )

        self._stack = QStackedWidget()
        global_page = QWidget()
        borders_grid = QGridLayout(global_page)
        borders_grid.setContentsMargins(0, 2, 0, 0)
        borders_grid.setHorizontalSpacing(10)
        borders_grid.setVerticalSpacing(8)
        borders_grid.addWidget(_label("Preajustes", "muted"), 0, 0)
        borders_grid.addLayout(_row(*presets, 1, spacing=5), 0, 1)
        borders_grid.addWidget(_label("Lados", "muted"), 1, 0, Qt.AlignmentFlag.AlignTop)
        sides = QGridLayout()
        sides.setContentsMargins(0, 0, 0, 0)
        sides.setHorizontalSpacing(16)
        sides.setVerticalSpacing(6)
        for n, box in enumerate(borders.values()):
            sides.addWidget(box, n // 3, n % 3)
        sides.setColumnStretch(3, 1)
        borders_grid.addLayout(sides, 1, 1)
        borders_grid.addWidget(_label("Trazo", "muted"), 2, 0)
        borders_grid.addLayout(_row(border_style_box, self.clear_custom_btn, 1, spacing=8), 2, 1)
        borders_grid.setColumnStretch(1, 1)

        cells_page = QWidget()
        cell_b_row = QHBoxLayout(cells_page)
        cell_b_row.setContentsMargins(0, 2, 0, 0)
        cell_b_row.setSpacing(10)
        diag_col = QVBoxLayout()
        diag_col.setContentsMargins(0, 0, 0, 0)
        diag_col.setSpacing(4)
        diag_col.addWidget(self.diagram, 0, Qt.AlignmentFlag.AlignTop)
        diag_col.addWidget(self.reset_btn, 0, Qt.AlignmentFlag.AlignTop)
        diag_col.addStretch(1)
        cell_b_row.addLayout(diag_col)

        cell_b_controls = QVBoxLayout()
        cell_b_controls.setContentsMargins(0, 0, 0, 0)
        cell_b_controls.setSpacing(6)
        cell_b_controls.addLayout(_row(_label("Trazo", "muted"), self.style_box, self.width_box, self.color_btn, 1, spacing=6))
        edges_grid = QGridLayout()
        edges_grid.setContentsMargins(0, 0, 0, 0)
        edges_grid.setHorizontalSpacing(4)
        edges_grid.setVerticalSpacing(4)
        for col_i, key in enumerate(("top", "bottom", "left", "right")):
            edges_grid.addWidget(self.edge_btns[key], 0, col_i)
        for col_i, key in enumerate(("outer", "inner_h", "inner_v", "all")):
            edges_grid.addWidget(self.edge_btns[key], 1, col_i)
        cell_b_controls.addLayout(edges_grid)
        cell_b_controls.addStretch(1)
        cell_b_row.addLayout(cell_b_controls, 1)

        self._stack.addWidget(global_page)
        self._stack.addWidget(cells_page)
        borders_col.addWidget(self._stack)

        self.scope.idClicked.connect(self.set_scope)
        self.set_scope(1 if start_scope == 1 else 0)

    def _base_border_color(self):
        return self._chosen_colors.get("borde") or ("#00219b" if self._get_table_style() == "juego" else "#888888")

    def _mark_brush_custom(self):
        self._brush_custom = True

    def _on_brush_style_changed(self):
        self._brush_custom = True
        st = self.style_box.currentData()
        self.width_box.setEnabled(st != "none")
        if st == "double" and (self.width_box.currentData() or 1) < 3:
            self.width_box.blockSignals(True)
            self.width_box.setCurrentIndex(self.width_box.findData(3))
            self.width_box.blockSignals(False)
        self.paint_color_btn()

    def paint_color_btn(self):
        if self.style_box.currentData() == "none":
            self.color_btn.setIcon(frames.swatch(None))
            self.color_btn.setToolTip("Color del borde individual: sin borde")
            return
        val = self._color["val"]
        shown_col = val or self._base_border_color()
        self.color_btn.setIcon(frames.swatch(shown_col))
        self.color_btn.setToolTip(
            f"Color del borde individual: {val}" if val else f"Color del borde individual: {shown_col} (de la tabla)"
        )

    def pick_color(self, color):
        clean = QColor(color).name() if color and QColor(color).isValid() else ""
        if clean:
            frames.remember_color(self._app, clean)
        self._color["val"] = clean
        self._brush_custom = True
        self.paint_color_btn()

    def brush(self):
        st = self.style_box.currentData() or "solid"
        if st == "none":
            return {"style": "none", "width": 0, "color": ""}
        w = int(self.width_box.currentData() or 1)
        if st == "double" and w < 3:
            w = 3
        return {"style": st, "width": w, "color": self._color["val"]}

    def _current_bmap(self, rects):
        return {
            (r, c): dict(self._grid.item(r, c).data(table_borders.CELL_BORDER_ROLE) or {}) if self._grid.item(r, c) else {}
            for r, c, _, _ in rects
        }

    def set_scope(self, idx):
        self._stack.setCurrentIndex(idx)
        (self._scope_cells_btn if idx == 1 else self._scope_table_btn).setChecked(True)
        self.refresh(sync_brush=(idx == 1))

    def refresh(self, *, sync_brush=False, reset_custom=False):
        if not shiboken6.isValid(self._grid) or not shiboken6.isValid(self.diagram):
            return
        if reset_custom:
            self._brush_custom = False
        rects = self._rectangles()
        sel = self._selected_origins()
        chosen_opts = self._options()
        t_style = self._get_table_style()
        bmap = self._current_bmap(rects)
        states, has_ih, has_iv = table_borders.summarize_selection_edges(
            rects, bmap, sel, chosen_opts, self._grid.rowCount(), self._grid.columnCount(), self._chosen_colors, t_style
        )
        active, detected = table_borders.selection_edge_activity(
            rects, bmap, sel, chosen_opts, self._grid.rowCount(), self._grid.columnCount(), self._chosen_colors, t_style
        )
        self.diagram.set_state(states, has_ih, has_iv)
        if "inner_h" in self.edge_btns:
            self.edge_btns["inner_h"].setEnabled(has_ih)
        if "inner_v" in self.edge_btns:
            self.edge_btns["inner_v"].setEnabled(has_iv)
        for key, btn in self.edge_btns.items():
            btn.blockSignals(True)
            btn.setChecked(bool(active.get(key)) and btn.isEnabled())
            btn.blockSignals(False)
        if sync_brush and not self._brush_custom:
            b_st, b_w, explicit_col, _ = detected
            self.style_box.blockSignals(True)
            idx_st = self.style_box.findData(b_st)
            if idx_st >= 0:
                self.style_box.setCurrentIndex(idx_st)
            self.style_box.blockSignals(False)
            self.width_box.blockSignals(True)
            idx_w = self.width_box.findData(max(1, min(10, int(b_w))))
            if idx_w >= 0:
                self.width_box.setCurrentIndex(idx_w)
            self.width_box.setEnabled(self.style_box.currentData() != "none")
            self.width_box.blockSignals(False)
            self._color["val"] = explicit_col
        self.paint_color_btn()
        custom = any(bmap.values())
        self.clear_custom_btn.setVisible(custom)
        if len(sel) == 1:
            r0, c0 = next(iter(sel))
            sel_txt = f"Celda {r0 + 1},{c0 + 1}"
        elif sel:
            sel_txt = f"{len(sel)} celdas"
        else:
            sel_txt = ""
        self._sel_label.setText(sel_txt if self.scope.checkedId() == 1 else ("Con bordes individuales" if custom else ""))

    def apply(self, edge, spec=None, *, toggle=False):
        """Aplica spec (o el trazo/grosor/color elegido) al borde edge de las celdas seleccionadas."""
        rects = self._rectangles()
        sel = self._selected_origins()
        if not sel:
            return
        with self._hist_group():
            bmap = self._current_bmap(rects)
            if edge == "reset":
                convert.apply_selection_borders(rects, bmap, sel, "reset")
            else:
                use_spec = dict(spec) if spec is not None else self.brush()
                if toggle and use_spec.get("style") != "none":
                    chosen_opts = self._options()
                    t_style = self._get_table_style()
                    states, _, _ = table_borders.summarize_selection_edges(
                        rects, bmap, sel, chosen_opts, self._grid.rowCount(), self._grid.columnCount(),
                        self._chosen_colors, t_style
                    )
                    if table_borders.edge_matches_spec(states, edge, use_spec, chosen_opts, self._chosen_colors, t_style):
                        use_spec = {"style": "none", "width": 0, "color": ""}
                convert.apply_selection_borders(rects, bmap, sel, edge, use_spec)
            for (r, c), val in bmap.items():
                if (it := self._grid.item(r, c)) is not None:
                    it.setData(table_borders.CELL_BORDER_ROLE, val or None)
            self.refresh(sync_brush=(edge == "reset"), reset_custom=(edge == "reset"))
            self._schedule_redraw()
