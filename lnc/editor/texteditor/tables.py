"""«Tabla…» del editor: la cuadrícula para escribir y unir celdas, el formato (alineación del texto,
también en vertical, y bordes) y la vista previa de cómo sale en el EPUB."""

import contextlib
import html
import re

import shiboken6
from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import Dialog
from lnc.qt.qtk import button as _button, label as _label, row as _row
from . import frames, rich_inline, table_borders
from .table_widgets import (
    RichCell,
    TableBorderPanel,
    _TablePreview,
    fit_grid_rows,
    open_swatch_menu,
    render_table_preview,
    restore_grid,
    snapshot_grid,
)

# plantilla -> (cabecera, filas, opciones de convert.TABLE_OPTIONS)
TEMPLATES = {
    "Personalizada": None,
    "Pantalla de estado": (True, [["Atributo", "Valor"], ["Nombre", ""], ["Nivel", "1"], ["HP / MP", "100 / 50"]],
                           ["sin-verticales"]),
    "Ficha de personaje": (True, [["Campo", "Detalle"], ["Nombre", ""], ["Título / Clase", ""], ["Habilidades", ""]],
                           []),
    "Habilidades": (True, [["Habilidad", "Nivel", "Efecto"], ["", "1", ""], ["", "1", ""]], []),
    "Lista sin bordes": (False, [["Objeto", "Cantidad"], ["Poción", "3"], ["Espada corta", "1"]],
                         list(convert.TABLE_BORDERS)),
}
ALIGNS = {"Izquierda": "i", "Centro": "c", "Derecha": "d", "Justificado": "j"}  # botón -> convert.CELL_ALIGNS
# la alineación de cada celda se guarda en la de su casilla de la cuadrícula
QT_ALIGN = {"i": Qt.AlignmentFlag.AlignLeft, "c": Qt.AlignmentFlag.AlignHCenter, "d": Qt.AlignmentFlag.AlignRight,
            "j": Qt.AlignmentFlag.AlignJustify}
VALIGNS = {"Arriba": "a", "En medio": "m", "Abajo": "b"}  # botón -> convert.CELL_VALIGNS
QT_VALIGN = {"a": Qt.AlignmentFlag.AlignTop, "m": Qt.AlignmentFlag.AlignVCenter, "b": Qt.AlignmentFlag.AlignBottom}
BORDER_PRESETS = convert.BORDER_PRESETS


def show(ed, found=None, start_tab=0, start_border_scope=0):
    """Crea una tabla tras el párrafo del cursor o, con found (Sheet.table_at), cambia o quita esa. Un deshacer."""
    win = Dialog(ed.win)
    win.setWindowTitle("Editar tabla" if found else "Tabla")
    win.resize(1060, 680)
    colors = theme.colors(ed.app.dark)
    init_rows = found[2] if found else [["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"], ["Celda 1", "Celda 2"]]
    init_head = found[3] if found else True
    init_options = found[4] if found else []
    init_aligns = found[5] if found else []
    init_valigns = found[6] if found else []
    init_spans = found[7] if found else None
    init_heights = found[8] if found else None
    init_table = editor.table_of(found[0]) if found else None
    init_bgs = editor.table_cell_bgs(init_table) if init_table is not None else []
    init_cell_borders = editor.table_cell_borders(init_table) if init_table is not None else []
    chosen_colors = convert.table_colors(init_options)  # {fondo/borde/texto/brillo: '#rrggbb'|'none'}
    columns, rows = QSpinBox(), QSpinBox()
    columns.setRange(1, 8)
    rows.setRange(1, 40)
    columns.setFixedWidth(74)
    rows.setFixedWidth(74)
    head = QCheckBox("Primera fila de cabecera")
    head.setChecked(init_head)
    template = QComboBox()
    template.addItems(list(TEMPLATES))
    template.setMinimumWidth(150)
    style_box = QComboBox()
    style_box.addItem("Normal", "")
    for code, label in convert.TABLE_STYLES.items():
        style_box.addItem(label, code)
    style_box.setMinimumWidth(145)
    style_box.setToolTip("Aspecto de la tabla en el EPUB y en la hoja")
    grid = QTableWidget(len(init_rows), 1)
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    grid.setWordWrap(True)
    grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    grid.setAlternatingRowColors(True)
    delegate = RichCell(grid)
    grid.setItemDelegate(delegate)
    grid.setStyleSheet(f"QTableWidget {{ gridline-color: {colors['line']}; }}")  # el tema las esconde

    # Formato: alineación de las celdas elegidas (botones, uno a la vez) y cada borde que se ve (casillas)
    aligns = QButtonGroup(win)
    for n, name in enumerate(ALIGNS):
        aligns.addButton(QPushButton(name, objectName="chip", checkable=True), n)  # el elegido, marcado con el acento
    valigns = QButtonGroup(win)
    for n, name in enumerate(VALIGNS):
        valigns.addButton(QPushButton(name, objectName="chip", checkable=True), n)
    borders = {option: QCheckBox(label) for option, label in convert.TABLE_BORDERS.items()}
    for option, box in borders.items():
        box.setToolTip(f"Borde: {box.text().lower()}")

    widths = [o for o in init_options if convert.COL_WIDTHS.fullmatch(o)]  # los de arrastrar los bordes en la hoja
    table_style = ""

    border_style_box = QComboBox()
    border_style_box.addItem("Sólido", "")
    for code, label in convert.TABLE_BORDER_STYLES.items():
        border_style_box.addItem(label, code)
    border_style_box.setMinimumWidth(145)
    border_style_box.setCurrentIndex(max(0, border_style_box.findData(convert.table_border_style(init_options))))

    width_box = QComboBox()
    for pct in (100, 90, 80, 70, 60, 50):
        width_box.addItem(f"{pct} %", pct)
    init_w = convert.table_width(init_options)
    if width_box.findData(init_w) < 0:
        width_box.addItem(f"{init_w} %", init_w)
    width_box.setMinimumWidth(86)
    width_box.setCurrentIndex(max(0, width_box.findData(init_w)))

    pos_box = QComboBox()
    pos_box.addItem("Izquierda", "")
    for code, label in convert.TABLE_POS.items():
        pos_box.addItem(label, code)
    pos_box.setMinimumWidth(115)
    pos_box.setCurrentIndex(max(0, pos_box.findData(convert.table_pos(init_options))))

    hist = {"obj": None}
    border_panel_ref = {"obj": None}

    @contextlib.contextmanager
    def _hist_group(record=True):
        if hist["obj"] is not None:
            with hist["obj"].group(record=record):
                yield
        else:
            yield

    def _hist_record():
        if hist["obj"] is not None:
            hist["obj"].record()

    def refresh_border_panel(*, sync_brush=False, reset_custom=False):
        if border_panel_ref["obj"] is not None:
            border_panel_ref["obj"].refresh(sync_brush=sync_brush, reset_custom=reset_custom)

    def schedule_redraw():
        if shiboken6.isValid(redraw):
            redraw.start()

    def options():
        """Conserva estilo, anchos, bordes, estilo de borde, ancho/posición y colores."""
        kept = [o for o in widths if convert.col_widths([o], grid.columnCount())]
        if table_style:
            kept.append(table_style)
        if bstyle := border_style_box.currentData():
            kept.append(bstyle)
        if (w_val := width_box.currentData()) and int(w_val) < 100:
            kept.append(f"ancho-{int(w_val)}")
            if p_val := pos_box.currentData():
                kept.append(p_val)
        for name in convert.FRAME_COLORS:
            val = chosen_colors.get(name)
            if name == "brillo" and val == "none":
                kept.append(convert.NO_GLOW)
            elif val:
                kept.append(f"{name}-{val.lstrip('#').lower()}")
        return [option for option, box in borders.items() if not box.isChecked()] + kept

    def letter(item):
        flags = item.textAlignment() if item is not None else 0
        return next((code for code, qt in QT_ALIGN.items() if code != "i" and flags & qt == qt), "i")

    def vletter(item):
        flags = item.textAlignment() if item is not None else 0
        return next((code for code, qt in QT_VALIGN.items() if code != "a" and flags & qt == qt), "a")

    def rectangles():
        """Qt da el mismo tamaño en las posiciones tapadas; solo interesa el origen de cada rectángulo."""
        cells, covered = [], set()
        for r in range(grid.rowCount()):
            for c in range(grid.columnCount()):
                if (r, c) in covered:
                    continue
                height, width = grid.rowSpan(r, c), grid.columnSpan(r, c)
                cells.append((r, c, height, width))
                if height > 1 or width > 1:
                    covered.update((rr, cc) for rr in range(r, r + height) for cc in range(c, c + width))
        return cells

    def starts(r):
        return [c for rr, c, _, _ in rectangles() if rr == r]

    def row_spans(r):
        """Columnas que ocupa cada celda de la fila r."""
        return [max(1, grid.columnSpan(r, c)) for c in starts(r)]

    def row_heights(r):
        return [grid.rowSpan(r, c) for c in starts(r)]

    def letters(r):
        """Letras de alineación (convert.CELL_ALIGNS) de la fila r, una por celda."""
        return "".join(letter(grid.item(r, c)) for c in starts(r))

    def vletters(r):
        """Letras de alineación vertical (convert.CELL_VALIGNS) de la fila r, una por celda."""
        return "".join(vletter(grid.item(r, c)) for c in starts(r))

    def align_items(code, items, vcode=None):
        """Alineación code (y, si viene, la vertical vcode) en las casillas: la otra se queda."""
        for item in items:
            if item is not None:
                item.setTextAlignment(QT_ALIGN[code or letter(item)] | QT_VALIGN[vcode or vletter(item)])

    def chosen_items():
        return grid.selectedItems() or [grid.currentItem()]

    def align_chosen(n):
        """Botón de alineación: a las celdas elegidas (Ctrl+A, toda la tabla)."""
        with _hist_group():
            align_items(list(ALIGNS.values())[n], chosen_items())

    def valign_chosen(n):
        with _hist_group():
            align_items(None, chosen_items(), list(VALIGNS.values())[n])

    def show_align():
        aligns.button(list(ALIGNS.values()).index(letter(grid.currentItem()))).setChecked(True)
        valigns.button(list(VALIGNS.values()).index(vletter(grid.currentItem()))).setChecked(True)

    def merge_chosen():
        """Une el rectángulo elegido y separa los textos con saltos si abarca varias filas."""
        with _hist_group():
            for box in grid.selectedRanges():
                cells = rectangles()
                bounds = convert.table_rectangle(box.topRow(), box.leftColumn(), box.rowCount(), box.columnCount(), cells)
                if bounds is None:
                    continue
                top, left, height, width = bounds
                # Conservar los bordes propios de los lados exteriores del rectángulo unido
                merged_cb = {}
                tl_cb = (grid.item(top, left).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(top, left) else {}
                bl_cb = (grid.item(top + height - 1, left).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(top + height - 1, left) else {}
                tr_cb = (grid.item(top, left + width - 1).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(top, left + width - 1) else {}
                for side, src in (("top", tl_cb), ("left", tl_cb), ("bottom", bl_cb), ("right", tr_cb)):
                    if side in src:
                        merged_cb[side] = dict(src[side])
                texts = []
                for r, c, h, w in cells:
                    if top <= r < top + height and left <= c < left + width:
                        item = grid.item(r, c)
                        if text := item.text().strip():
                            texts.append(text)
                        item.setText("")
                        item.setData(table_borders.CELL_BORDER_ROLE, None)
                        if h > 1 or w > 1:
                            grid.setSpan(r, c, 1, 1)
                grid.item(top, left).setText(("<br/>" if height > 1 else " ").join(texts))
                grid.item(top, left).setData(table_borders.CELL_BORDER_ROLE, merged_cb or None)
                grid.setSpan(top, left, height, width)
            refresh_cell_bg_btn()
            refresh_border_panel(sync_brush=True)
            schedule_redraw()

    def split_chosen():
        """Separa las celdas unidas; el texto queda en la primera de cada unión."""
        with _hist_group():
            picked = [(item.row(), item.column()) for item in chosen_items() if item is not None]
            for r, c, h, w in rectangles():
                if (h > 1 or w > 1) and any(r <= rr < r + h and c <= cc < c + w for rr, cc in picked):
                    grid.setSpan(r, c, 1, 1)
            refresh_cell_bg_btn()
            refresh_border_panel(sync_brush=True)
            schedule_redraw()

    def set_row_spans(r, spans):
        """Une las celdas de la fila r como dice spans (la que no cabe, hasta la última columna)."""
        c = 0
        for span in spans:
            if c >= grid.columnCount():
                break
            span = min(span, grid.columnCount() - c)
            if span > 1 or grid.columnSpan(r, c) > 1:
                grid.setSpan(r, c, 1, span)
            c += span

    def set_options(chosen):
        """Bordes de chosen y, si trae la de toda la tabla (plantilla), su alineación en todas las celdas."""
        nonlocal table_style
        table_style = next((o for o in chosen if o in convert.TABLE_STYLES), "")
        style_box.blockSignals(True)
        style_box.setCurrentIndex(max(0, style_box.findData(table_style)))
        style_box.blockSignals(False)
        for option, box in borders.items():
            box.setChecked(option not in chosen)
        code = convert.cell_aligns(chosen, 1)
        align_items(code, [grid.item(r, c) for r in range(grid.rowCount()) for c in range(grid.columnCount())])

    def style_cells():
        """Cabecera en negrita y tintada; respeta el color de fondo propio de cada celda."""
        bold = QFont(grid.font())
        bold.setBold(True)
        normal = QFont(grid.font())
        tint, clear = QColor(colors["sel"]), QColor(Qt.GlobalColor.transparent)
        for r in range(grid.rowCount()):
            for c in range(grid.columnCount()):
                item = grid.item(r, c)
                if item is None:
                    item = QTableWidgetItem("")
                    grid.setItem(r, c, item)
                if r == 0:
                    item.setFont(bold if head.isChecked() else normal)
                own = item.data(Qt.ItemDataRole.UserRole) or ""
                if own and QColor(own).isValid():
                    bg_c = QColor(own)
                    item.setBackground(bg_c)
                    lum = 0.299 * bg_c.red() + 0.587 * bg_c.green() + 0.114 * bg_c.blue()
                    item.setForeground(QColor("#1a1a1a") if lum >= 150 else QColor("#ececec"))
                elif r == 0 and head.isChecked():
                    item.setBackground(tint)
                    item.setData(Qt.ItemDataRole.ForegroundRole, None)
                else:
                    item.setBackground(clear)
                    item.setData(Qt.ItemDataRole.ForegroundRole, None)

    def read_cell_bgs():
        """[[color '#rrggbb' o '' de cada celda]] en orden de filas."""
        return [[(grid.item(r, c).data(Qt.ItemDataRole.UserRole) or "") if grid.item(r, c) else ""
                 for c in starts(r)] for r in range(grid.rowCount())]

    def read_cell_borders():
        """[[{lado: {style, width, color}} de cada celda]] en orden de filas."""
        return [[dict(grid.item(r, c).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(r, c) else {}
                 for c in starts(r)] for r in range(grid.rowCount())]

    def clear_all_cell_borders():
        with _hist_group():
            for r in range(grid.rowCount()):
                for c in range(grid.columnCount()):
                    if (it := grid.item(r, c)) is not None:
                        it.setData(table_borders.CELL_BORDER_ROLE, None)
            refresh_border_panel(sync_brush=True, reset_custom=True)
            schedule_redraw()

    def selected_origins():
        """Conjunto de (r, c) origen de las celdas seleccionadas (o la del cursor)."""
        rects = rectangles()
        occ = {(rr, cc): (r, c) for r, c, h, w in rects for rr in range(r, r + h) for cc in range(c, c + w)}
        picked = set()
        for box in grid.selectedRanges():
            for rr in range(box.topRow(), box.bottomRow() + 1):
                for cc in range(box.leftColumn(), box.rightColumn() + 1):
                    if (rr, cc) in occ:
                        picked.add(occ[rr, cc])
        if not picked and (cur := grid.currentItem()) is not None:
            if (cur.row(), cur.column()) in occ:
                picked.add(occ[cur.row(), cur.column()])
        return picked

    def set_chosen_cell_bg(color):
        """Aplica o quita (None/'') el color de fondo de las celdas seleccionadas en la cuadrícula."""
        with _hist_group():
            clean = QColor(color).name() if color and QColor(color).isValid() else ""
            if clean:
                frames.remember_color(ed.app, clean)
            for item in chosen_items():
                if item is not None:
                    item.setData(Qt.ItemDataRole.UserRole, clean)
            style_cells()
            refresh_cell_bg_btn()
            schedule_redraw()

    def sync_counts():
        for box, value in ((rows, grid.rowCount()), (columns, grid.columnCount())):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)

    def load_grid(data, has_head, spans=None, heights=None):
        """Coloca las celdas propias de cada fila y aplica sus uniones."""
        empty = [[] for _ in data]
        cols, placed, _ = convert.table_grid(list(zip(data, spans or empty, heights or empty)))
        grid.clearSpans()
        grid.setRowCount(len(data))
        grid.setColumnCount(cols)
        for r, cells in enumerate(placed):
            values = {c: data[r][n] for n, c, _, _ in cells if n is not None}
            for c in range(cols):
                grid.setItem(r, c, QTableWidgetItem(values.get(c, "")))
            for _, c, w, h in cells:
                if w > 1 or h > 1:
                    grid.setSpan(r, c, h, w)
        sync_counts()
        head.setChecked(has_head)
        style_cells()

    def read_grid():
        """Las filas, una casilla por celda (la unida, una)."""
        return [[(grid.item(r, c).text() if grid.item(r, c) else "") for c in starts(r)]
                for r in range(grid.rowCount())]

    def resize_grid():
        with _hist_group():
            old_c = grid.columnCount()
            grid.setRowCount(rows.value())
            grid.setColumnCount(columns.value())
            for r in range(grid.rowCount()):
                for c in range(grid.columnCount()):
                    if grid.item(r, c) is None:
                        grid.setItem(r, c, QTableWidgetItem(
                            f"Columna {c + 1}" if r == 0 and head.isChecked() and c >= old_c else ""))
            style_cells()
            refresh_cell_bg_btn()
            refresh_border_panel(sync_brush=True)

    def add_row():
        if grid.rowCount() >= 40:
            return
        with _hist_group():
            at = grid.currentRow() + 1 if grid.currentRow() >= 0 else grid.rowCount()
            grid.insertRow(at)
            for c in range(grid.columnCount()):
                grid.setItem(at, c, QTableWidgetItem(""))
            sync_counts()
            style_cells()
            grid.setCurrentCell(at, max(0, grid.currentColumn()))
            refresh_cell_bg_btn()
            refresh_border_panel(sync_brush=True)

    def del_row():
        if grid.rowCount() <= 1:
            return
        with _hist_group():
            grid.removeRow(grid.currentRow() if grid.currentRow() >= 0 else grid.rowCount() - 1)
            sync_counts()
            style_cells()
            refresh_cell_bg_btn()
            refresh_border_panel(sync_brush=True)

    def add_col():
        if grid.columnCount() >= 8:
            return
        with _hist_group():
            at = grid.currentColumn() + 1 if grid.currentColumn() >= 0 else grid.columnCount()
            grid.insertColumn(at)
            for r in range(grid.rowCount()):
                grid.setItem(r, at, QTableWidgetItem(f"Columna {at + 1}" if r == 0 and head.isChecked() else ""))
            sync_counts()
            style_cells()
            refresh_cell_bg_btn()
            refresh_border_panel(sync_brush=True)

    def del_col():
        if grid.columnCount() <= 1:
            return
        with _hist_group():
            grid.removeColumn(grid.currentColumn() if grid.currentColumn() >= 0 else grid.columnCount() - 1)
            sync_counts()
            style_cells()
            refresh_cell_bg_btn()
            refresh_border_panel(sync_brush=True)

    def move_row(delta):
        r = grid.currentRow()
        target = r + delta
        if r < 0 or not 0 <= target < grid.rowCount():
            return
        if any(h > 1 and start <= max(r, target) and start + h > min(r, target) for start, _, h, _ in rectangles()):
            return  # intercambiar una fila partiría las celdas altas que la atraviesan
        with _hist_group():
            moved = row_spans(r), row_spans(target)
            for row in (r, target):
                for c in starts(row):
                    if grid.columnSpan(row, c) > 1:
                        grid.setSpan(row, c, 1, 1)
            for c in range(grid.columnCount()):  # las casillas enteras: con su alineación y sus uniones
                a, b = grid.takeItem(r, c), grid.takeItem(target, c)
                grid.setItem(r, c, b or QTableWidgetItem(""))
                grid.setItem(target, c, a or QTableWidgetItem(""))
            set_row_spans(r, moved[1])
            set_row_spans(target, moved[0])
            style_cells()
            grid.setCurrentCell(target, max(0, grid.currentColumn()))
            refresh_cell_bg_btn()
            refresh_border_panel(sync_brush=True)

    def apply_template(name):
        chosen = TEMPLATES.get(name)
        if chosen:
            with _hist_group():
                load_grid(chosen[1], chosen[0])
                set_options(chosen[2])
                refresh_cell_bg_btn()
                refresh_border_panel(sync_brush=True, reset_custom=True)

    def wrap_cells(tag):
        """Negrita o cursiva en el editor activo (si se edita una celda) o en las celdas elegidas."""
        if (active := delegate.active_editor()) is not None:
            if tag == "b":
                active.toggle_bold(line_fallback=True)
            elif tag == "i":
                active.toggle_italic(line_fallback=True)
            return
        with _hist_group():
            for item in grid.selectedItems() or [grid.currentItem()]:
                if item is None:
                    continue
                item.setText(rich_inline.toggle_markup(item.text(), tag))
            style_cells()
            schedule_redraw()

    def preset(name):
        with _hist_group():
            for r in range(grid.rowCount()):
                for c in range(grid.columnCount()):
                    if (it := grid.item(r, c)) is not None:
                        it.setData(table_borders.CELL_BORDER_ROLE, None)
            for option, box in borders.items():
                box.setChecked(option not in BORDER_PRESETS[name])
            refresh_border_panel(sync_brush=True, reset_custom=True)
            schedule_redraw()

    def style_changed(n):
        nonlocal table_style
        table_style = style_box.itemData(n) or ""
        refresh_border_panel(sync_brush=True, reset_custom=True)
        _hist_record()
        schedule_redraw()

    columns.valueChanged.connect(lambda _: resize_grid())
    rows.valueChanged.connect(lambda _: resize_grid())
    head.toggled.connect(lambda _: style_cells())
    aligns.idClicked.connect(align_chosen)
    valigns.idClicked.connect(valign_chosen)
    grid.currentCellChanged.connect(lambda *_: show_align())
    template.currentTextChanged.connect(apply_template)
    redraw = QTimer(win, singleShot=True, interval=0)  # muchos cambios seguidos, un solo repintado
    style_box.currentIndexChanged.connect(style_changed)
    load_grid(init_rows, init_head, init_spans, init_heights)
    for r, row_bgs in enumerate(init_bgs):
        for c, bg in zip(starts(r), row_bgs):
            if bg and (it := grid.item(r, c)) is not None:
                it.setData(Qt.ItemDataRole.UserRole, bg)
    for r, row_cbs in enumerate(init_cell_borders):
        for c, cb in zip(starts(r), row_cbs):
            if cb and (it := grid.item(r, c)) is not None:
                it.setData(table_borders.CELL_BORDER_ROLE, dict(cb))
    style_cells()
    set_options(init_options)
    for r, (codes, vcodes) in enumerate(zip(init_aligns, init_valigns or [""] * len(init_aligns))):
        for c, code, vcode in zip(starts(r), codes, vcodes.ljust(len(codes), "a")):
            align_items(code, [grid.item(r, c)], vcode)
    grid.setCurrentCell(0, 0)
    show_align()

    # Selectores de color de tabla (fondo, borde, letra, brillo) y de celda seleccionada
    color_buttons = {}

    def paint_color_btn(name):
        btn = color_buttons[name]
        val = chosen_colors.get(name)
        btn.setIcon(frames.swatch(None if val == "none" else val))
        shown_val = "ninguno" if val == "none" else val or "del estilo"
        btn.setToolTip(f"{convert.FRAME_COLORS[name]} de la tabla: {shown_val}")

    def pick_table_color(name, color):
        if color == "none":
            chosen_colors[name] = "none"
        elif color:
            chosen_colors[name] = QColor(color).name()
            frames.remember_color(ed.app, chosen_colors[name])
        else:
            chosen_colors.pop(name, None)
        paint_color_btn(name)
        refresh_border_panel(sync_brush=True, reset_custom=True)
        _hist_record()
        schedule_redraw()

    for name, label in convert.FRAME_COLORS.items():
        btn = QToolButton(win)
        btn.setText(f" {label}")
        btn.setIconSize(QSize(14, 14))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setMinimumHeight(30)
        btn.clicked.connect(lambda _=False, n=name, b=btn: open_swatch_menu(
            win, ed.app, lambda c, n=n: pick_table_color(n, c), allow_none=(n == "brillo"),
            title=f"{convert.FRAME_COLORS[n]} de la tabla", current=chosen_colors.get(n)
        ).exec(b.mapToGlobal(b.rect().bottomLeft())))
        color_buttons[name] = btn
        paint_color_btn(name)

    cell_bg_btn = QToolButton(win)
    cell_bg_btn.setText(" Color de celda")
    cell_bg_btn.setIcon(frames.swatch(None))
    cell_bg_btn.setIconSize(QSize(14, 14))
    cell_bg_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    cell_bg_btn.setFixedHeight(28)
    cell_bg_btn.setToolTip("Color de fondo de las celdas seleccionadas")

    def refresh_cell_bg_btn():
        if not shiboken6.isValid(grid) or not shiboken6.isValid(cell_bg_btn):
            return
        sel = selected_origins()
        bgs = [(grid.item(r, c).data(Qt.ItemDataRole.UserRole) or "") if grid.item(r, c) else "" for r, c in sel]
        valid = [c for c in bgs if c and QColor(c).isValid()]
        active_qss = (
            f"QToolButton {{ background: {colors['sel']}; border-color: {colors['acc']}; color: {colors['ink']}; }}"
            f"QToolButton:hover {{ background: {colors['hover']}; }}"
        )
        if bgs and len(valid) == len(bgs) and len(set(valid)) == 1:
            col = valid[0]
            cell_bg_btn.setIcon(frames.swatch(col))
            cell_bg_btn.setToolTip(f"Color de fondo de las celdas seleccionadas: {col}")
            cell_bg_btn.setStyleSheet(active_qss)
        elif valid:
            cell_bg_btn.setIcon(frames.swatch(valid[0]))
            cell_bg_btn.setToolTip("Color de fondo de las celdas seleccionadas: varios")
            cell_bg_btn.setStyleSheet(active_qss)
        else:
            cell_bg_btn.setIcon(frames.swatch(None))
            cell_bg_btn.setToolTip("Color de fondo de las celdas seleccionadas: sin color propio")
            cell_bg_btn.setStyleSheet("")

    cell_bg_btn.clicked.connect(lambda: open_swatch_menu(
        win, ed.app, set_chosen_cell_bg, title="Color de fondo de la celda",
        current=(grid.currentItem().data(Qt.ItemDataRole.UserRole) if grid.currentItem() else None)
    ).exec(cell_bg_btn.mapToGlobal(cell_bg_btn.rect().bottomLeft())))

    add_r_btn, del_r_btn = _button("+", add_row), _button("−", del_row)
    add_c_btn, del_c_btn = _button("+", add_col), _button("−", del_col)
    up_btn, down_btn = _button("↑", lambda: move_row(-1)), _button("↓", lambda: move_row(1))
    bold_btn, italic_btn = _button("N", lambda: wrap_cells("b")), _button("C", lambda: wrap_cells("i"))
    merge_btn, split_btn = _button("Unir", merge_chosen), _button("Separar", split_chosen)
    for icon_btn in (add_r_btn, del_r_btn, up_btn, down_btn, add_c_btn, del_c_btn, bold_btn, italic_btn):
        icon_btn.setFixedSize(28, 28)
        icon_btn.setStyleSheet("padding: 0;")
    bold_btn.setStyleSheet("font-weight: bold; padding: 0;")
    italic_btn.setStyleSheet("font-style: italic; padding: 0;")
    bold_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    italic_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    merge_btn.setFixedHeight(28)
    split_btn.setFixedHeight(28)
    for btn, tip_text in ((add_r_btn, "Añadir una fila bajo la elegida"), (del_r_btn, "Quitar la fila elegida"),
                          (up_btn, "Subir la fila elegida"), (down_btn, "Bajar la fila elegida"),
                          (add_c_btn, "Añadir una columna tras la elegida"),
                          (del_c_btn, "Quitar la columna elegida"),
                          (bold_btn, "Negrita en las celdas elegidas (otra vez la quita)"),
                          (italic_btn, "Cursiva en las celdas elegidas (otra vez la quita)"),
                          (merge_btn, "Unir las celdas elegidas en un rectángulo"),
                          (split_btn, "Separar las celdas unidas elegidas")):
        btn.setToolTip(tip_text)
    presets = [_button(name, lambda n=name: preset(n)) for name in BORDER_PRESETS]
    ok = _button("Aplicar" if found else "Insertar", win.accept, "primary")
    ok.setMinimumWidth(104)
    cancel = _button("Cancelar", win.reject)
    cancel.setMinimumWidth(90)
    removed = {"yes": False}

    def remove_table():
        removed["yes"] = True
        win.accept()

    def vsep():
        line = QFrame(objectName="sep")
        line.setFixedWidth(1)
        return line

    def hsep():
        line = QFrame(objectName="sep")
        line.setFixedHeight(1)
        return line

    # La vista previa sitúa la tabla entre los párrafos de alrededor.
    cursor_block = ed.sheet.textCursor().block()
    before, following = (found[0].previous(), found[1].next()) if found else (cursor_block, cursor_block.next())

    def around(block):
        text = block.text().replace(chr(0xFFFC), "").strip() if block.isValid() else ""  # sin las ilustraciones
        return html.escape(text if len(text) <= 240 else text[:240].rstrip() + "…")

    preview = _TablePreview()
    preview.setOpenLinks(False)
    # página clara, como un lector, también con el tema oscuro
    preview.setStyleSheet(f"QTextBrowser {{ background: #ffffff; color: #1a1a1a; border: 1px solid {colors['line']}; "
                          "border-radius: 8px; }")
    preview.document().setDocumentMargin(22)
    preview.document().setDefaultStyleSheet(
        "body { font-family: Georgia, serif; color: #1a1a1a; }"
        "p { text-indent: 1.5em; text-align: justify; margin: 0.6em 0; color: #9a9a9a; }"
        "td, th { text-align: left; vertical-align: top; }")
    context = {"before": around(before), "after": around(following)}

    def render():
        data, has_head, chosen = read_grid(), head.isChecked(), options()
        bgs_rows = read_cell_bgs()
        cborders_rows = read_cell_borders()
        table_rows = [
            (" | ".join(re.sub(r"\s*\|\s*", " / ", c.replace("\n", " ").strip()) for c in row),
             has_head and r == 0, chosen + convert.align_options(letters(r)) + convert.valign_options(vletters(r))
             + convert.spans_options(row_spans(r)) + convert.rowspans_options(row_heights(r))
             + convert.cell_bgs_options(bgs_rows[r]) + convert.cell_borders_options(cborders_rows[r]))
            for r, row in enumerate(data)
        ]
        render_table_preview(preview, context, table_rows, grid.columnCount(), chosen, table_style)

    def fit_rows():
        fit_grid_rows(grid, delegate, rectangles())

    class _GridResizeWatch(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() in (QEvent.Type.Resize, QEvent.Type.Show):
                schedule_redraw()
            return False

    grid_watch = _GridResizeWatch(grid)
    grid.viewport().installEventFilter(grid_watch)
    redraw.timeout.connect(lambda: (fit_rows(), render()))
    grid.horizontalHeader().sectionResized.connect(lambda *_: schedule_redraw())
    model = grid.model()
    for signal in (model.dataChanged, model.rowsInserted, model.rowsRemoved, model.columnsInserted,
                   model.columnsRemoved, model.modelReset, head.toggled,
                   border_style_box.currentIndexChanged, width_box.currentIndexChanged, pos_box.currentIndexChanged,
                   *(box.toggled for box in borders.values())):
        # al cerrar, la cuadrícula se vacía cuando el temporizador ya no existe
        signal.connect(lambda *_: schedule_redraw())

    def on_model_data_changed(_tl, _br, roles=()):
        if not roles or Qt.ItemDataRole.EditRole in roles or Qt.ItemDataRole.DisplayRole in roles:
            _hist_record()

    model.dataChanged.connect(on_model_data_changed)
    for rec_sig in (head.toggled, border_style_box.currentIndexChanged, width_box.currentIndexChanged,
                    pos_box.currentIndexChanged, *(box.toggled for box in borders.values())):
        rec_sig.connect(lambda *_: _hist_record())

    undo_btn = _button(theme.ICONS["undo"], lambda: hist["obj"] and hist["obj"].undo())
    redo_btn = _button(theme.ICONS["redo"], lambda: hist["obj"] and hist["obj"].redo())
    for hbtn, htip in ((undo_btn, "Deshacer el último cambio en este editor (Ctrl+Z)"),
                       (redo_btn, "Rehacer el cambio deshecho en este editor (Ctrl+Y)")):
        hbtn.setFixedSize(28, 28)
        hbtn.setStyleSheet("padding: 0;")
        hbtn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hbtn.setToolTip(htip)

    # Barra superior en tarjeta: plantilla, estilo, tamaño, cabecera y deshacer/rehacer local del diálogo
    header = QFrame(objectName="card")
    header.setLayout(_row(
        _label("Plantilla", "muted"), template,
        _label("Estilo", "muted"), style_box, vsep(),
        _label("Columnas", "muted"), columns,
        _label("Filas", "muted"), rows, vsep(),
        head, 1, undo_btn, redo_btn,
        spacing=10, margins=(12, 10, 12, 10),
    ))

    # Columna izquierda en tarjeta: barra de estructura + barra de formato + cuadrícula
    controls = QFrame(objectName="card")
    left = QVBoxLayout(controls)
    left.setContentsMargins(12, 10, 12, 10)
    left.setSpacing(8)
    left.addLayout(_row(
        _label("Filas", "muted"), add_r_btn, del_r_btn, up_btn, down_btn, vsep(),
        _label("Columnas", "muted"), add_c_btn, del_c_btn, vsep(),
        _label("Celdas", "muted"), merge_btn, split_btn, 1,
        spacing=5,
    ))
    left.addLayout(_row(
        _label("Formato", "muted"), bold_btn, italic_btn, vsep(),
        cell_bg_btn, 1, _label("Ctrl+A: toda la tabla", "muted"),
        spacing=6,
    ))
    left.addWidget(grid, 1)
    tip = _label("Doble clic o Tab para editar las celdas. Mayús+Intro: salto de línea; Ctrl+B/Ctrl+I o N/C: formato.", "muted")
    tip.setTextFormat(Qt.TextFormat.PlainText)
    tip.setWordWrap(True)
    left.addWidget(tip)

    # Columna derecha: tarjeta de propiedades con 2 pestañas + tarjeta amplia de vista previa
    props_card = QFrame(objectName="card")
    props_col = QVBoxLayout(props_card)
    props_col.setContentsMargins(12, 8, 12, 10)
    props_col.setSpacing(6)
    props_tabs = QTabWidget()
    props_tabs.setDocumentMode(True)
    props_tabs.tabBar().setDrawBase(False)
    props_tabs.tabBar().setUsesScrollButtons(False)
    props_tabs.setStyleSheet(f"QTabWidget::pane {{ border: 0; border-top: 1px solid {colors['line']}; background: transparent; }}")

    design_tab = QWidget()
    design_grid = QGridLayout(design_tab)
    design_grid.setContentsMargins(0, 10, 0, 2)
    design_grid.setHorizontalSpacing(10)
    design_grid.setVerticalSpacing(8)
    design_grid.addWidget(_label("Horizontal", "muted"), 0, 0)
    design_grid.addLayout(_row(*aligns.buttons(), 1, spacing=5), 0, 1)
    design_grid.addWidget(_label("Vertical", "muted"), 1, 0)
    design_grid.addLayout(_row(*valigns.buttons(), 1, spacing=5), 1, 1)
    design_grid.addWidget(_label("Tamaño", "muted"), 2, 0)
    design_grid.addLayout(_row(_label("Ancho", "muted"), width_box, _label("Posición", "muted"), pos_box, 1, spacing=8), 2, 1)
    design_grid.addWidget(_label("Colores", "muted"), 3, 0)
    color_row = QHBoxLayout()
    color_row.setContentsMargins(0, 0, 0, 0)
    color_row.setSpacing(6)
    for btn in color_buttons.values():
        color_row.addWidget(btn, 1)
    design_grid.addLayout(color_row, 3, 1)
    design_grid.setColumnStretch(1, 1)

    border_panel = TableBorderPanel(
        win, ed.app, grid, colors, borders, border_style_box, presets,
        rectangles=rectangles, selected_origins=selected_origins, options=options,
        chosen_colors=chosen_colors, get_table_style=lambda: table_style,
        clear_all=clear_all_cell_borders, hist_group=_hist_group,
        schedule_redraw=schedule_redraw, start_scope=start_border_scope,
    )
    border_panel_ref["obj"] = border_panel

    grid.itemSelectionChanged.connect(lambda: (refresh_cell_bg_btn(), border_panel.refresh(sync_brush=True)))
    grid.currentCellChanged.connect(lambda *_: (refresh_cell_bg_btn(), border_panel.refresh(sync_brush=True)))
    border_style_box.currentIndexChanged.connect(lambda *_: border_panel.refresh(sync_brush=True, reset_custom=True))
    for box in borders.values():
        box.toggled.connect(lambda *_: border_panel.refresh(sync_brush=True, reset_custom=True))

    props_tabs.addTab(design_tab, "Diseño y celdas")
    props_tabs.addTab(border_panel.tab, "Bordes")
    if start_tab in (0, 1):
        props_tabs.setCurrentIndex(start_tab)
    props_col.addWidget(props_tabs)

    preview_card = QFrame(objectName="card")
    preview_col = QVBoxLayout(preview_card)
    preview_col.setContentsMargins(12, 10, 12, 10)
    preview_col.setSpacing(8)
    preview_col.addLayout(_row(_label("Vista previa en el EPUB", "section"), 1, _label("En contexto", "muted")))
    preview.setMinimumHeight(210)
    preview_col.addWidget(preview, 1)
    hint = _label("En gris, los párrafos vecinos. El tamaño de letra lo pone el lector.", "muted")
    hint.setWordWrap(True)
    preview_col.addWidget(hint)

    shown = QWidget()
    right = QVBoxLayout(shown)
    right.setContentsMargins(0, 0, 0, 0)
    right.setSpacing(10)
    right.addWidget(props_card)
    right.addWidget(preview_card, 1)

    split = QSplitter(Qt.Orientation.Horizontal)
    split.addWidget(controls)
    split.addWidget(shown)
    split.setStretchFactor(0, 11)
    split.setStretchFactor(1, 10)
    split.setSizes([560, 480])
    split.setChildrenCollapsible(False)
    split.splitterMoved.connect(lambda *_: schedule_redraw())

    column = QVBoxLayout(win)
    column.setContentsMargins(14, 12, 14, 12)
    column.setSpacing(10)
    column.addWidget(header)
    column.addWidget(split, 1)
    column.addWidget(hsep())
    if found:
        drop_btn = _button("Quitar tabla", remove_table, "warn")
        column.addLayout(_row(drop_btn, 1, cancel, ok, spacing=8))
    else:
        drop_btn = None
        column.addLayout(_row(1, cancel, ok, spacing=8))

    def take_snapshot():
        r_cnt, c_cnt, spans_snap, cells_snap, cur_rc = snapshot_grid(grid, rectangles())
        return (
            r_cnt, c_cnt, head.isChecked(), table_style,
            border_style_box.currentData() or "", int(width_box.currentData() or 100),
            pos_box.currentData() or "", list(widths),
            {opt: box.isChecked() for opt, box in borders.items()},
            dict(chosen_colors), spans_snap, cells_snap, cur_rc,
        )

    def restore_snapshot(snap):
        nonlocal table_style
        (r_cnt, c_cnt, has_h, t_style, b_style, w_val, p_val, w_list,
         b_checks, t_cols, spans_snap, cells_snap, cur_rc) = snap
        table_style = t_style
        widths[:] = list(w_list)
        chosen_colors.clear()
        chosen_colors.update(t_cols)
        for cname in color_buttons:
            paint_color_btn(cname)
        for widget, val in ((style_box, t_style), (border_style_box, b_style), (width_box, w_val), (pos_box, p_val)):
            widget.blockSignals(True)
            widget.setCurrentIndex(max(0, widget.findData(val)))
            widget.blockSignals(False)
        head.blockSignals(True)
        head.setChecked(has_h)
        head.blockSignals(False)
        for opt, box in borders.items():
            box.blockSignals(True)
            box.setChecked(b_checks.get(opt, True))
            box.blockSignals(False)
        restore_grid(grid, r_cnt, c_cnt, spans_snap, cells_snap, cur_rc)
        sync_counts()
        style_cells()
        show_align()
        refresh_cell_bg_btn()
        border_panel.refresh(sync_brush=True, reset_custom=True)
        schedule_redraw()

    def sync_history_buttons(can_u, can_r):
        if shiboken6.isValid(undo_btn):
            undo_btn.setEnabled(can_u)
        if shiboken6.isValid(redo_btn):
            redo_btn.setEnabled(can_r)

    history = rich_inline.DialogHistory(take_snapshot, restore_snapshot, sync_history_buttons, key=lambda s: s[:-1])
    hist["obj"] = history

    class _TableHistoryKeys(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Type.KeyPress and delegate.active_editor() is None:
                mods = ev.modifiers()
                ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
                shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
                if ev.matches(QKeySequence.StandardKey.Redo) or (ctrl and shift and ev.key() == Qt.Key.Key_Z):
                    history.redo()
                    return True
                if ev.matches(QKeySequence.StandardKey.Undo):
                    history.undo()
                    return True
            return False

    history_keys = _TableHistoryKeys(win)
    win.installEventFilter(history_keys)
    grid.installEventFilter(history_keys)

    win.parts = {"table": grid, "columns": columns, "rows": rows, "head": head, "template": template,
                 "style": style_box, "border_style": border_style_box, "width": width_box, "pos": pos_box,
                 "colors": color_buttons, "pick_color": pick_table_color, "cell_bg": cell_bg_btn,
                 "set_cell_bg": set_chosen_cell_bg, "read_bgs": read_cell_bgs, "fit_rows": fit_rows,
                 "add_row": add_row, "del_row": del_row, "add_col": add_col, "del_col": del_col,
                 "move_up": lambda: move_row(-1), "move_down": lambda: move_row(1), "read": read_grid,
                 "bold": lambda: wrap_cells("b"), "italic": lambda: wrap_cells("i"), "preview": preview,
                 "render": render, "aligns": aligns, "borders": borders, "preset": preset, "options": options,
                 "letters": letters, "align": align_chosen, "valigns": valigns, "vletters": vletters,
                 "valign": valign_chosen, "join": merge_chosen, "unjoin": split_chosen, "spans": row_spans,
                 "props_tabs": props_tabs, "border_scope": border_panel.scope, "set_border_scope": border_panel.set_scope,
                 "cell_border_style": border_panel.style_box, "cell_border_width": border_panel.width_box,
                 "cell_border_color": border_panel.color_btn, "pick_cell_border_color": border_panel.pick_color,
                 "apply_cell_border": border_panel.apply, "clear_cell_borders": clear_all_cell_borders,
                 "read_cell_borders": read_cell_borders, "border_diagram": border_panel.diagram,
                 "border_edge_btns": border_panel.edge_btns, "reset_cell_borders": border_panel.reset_btn,
                 "undo": history.undo, "redo": history.redo, "undo_btn": undo_btn, "redo_btn": redo_btn,
                 "ok": ok, "cancel": cancel, "remove": drop_btn}
    refresh_cell_bg_btn()
    border_panel.refresh(sync_brush=True, reset_custom=True)
    history.reset()
    fit_rows()
    QTimer.singleShot(0, fit_rows)
    render()
    ed.table_window = win
    if win.exec():
        if removed["yes"] and found:
            ed.on_sheet(lambda: ed.sheet.delete_table(found[:2]))
        else:
            data, has_head, chosen = read_grid(), head.isChecked(), options()
            codes = [letters(r) for r in range(grid.rowCount())]
            vcodes, spans = [vletters(r) for r in range(grid.rowCount())], [row_spans(r) for r in range(grid.rowCount())]
            heights = [row_heights(r) for r in range(grid.rowCount())]
            cell_bgs = read_cell_bgs()
            cell_borders = read_cell_borders()
            ed.on_sheet(lambda: ed.sheet.set_table(data, head=has_head, replace=found[:2] if found else None,
                                                   options=chosen, aligns=codes, valigns=vcodes, spans=spans,
                                                   heights=heights, cell_bgs=cell_bgs, cell_borders=cell_borders))
