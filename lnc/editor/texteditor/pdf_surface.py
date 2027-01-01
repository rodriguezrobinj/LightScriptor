"""Superficie virtualizada y caché LRU de imágenes para el visor PDF nativo Qt."""

from collections import OrderedDict
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from lnc.qt import theme


STATUS_PREPARING = "Preparando"
STATUS_UPDATING = "Actualizando"
STATUS_PROVISIONAL = "Vista provisional"
STATUS_UPDATED = "PDF actualizado"
STATUS_FAILED = "No se pudo actualizar"

VIEW_SINGLE = "single"
VIEW_DOUBLE = "double"
VIEW_CONTINUOUS = "continuous"

ZOOM_FIT_WIDTH = "fit_width"
ZOOM_FIT_PAGE = "fit_page"
ZOOM_ACTUAL = "actual"
ZOOM_CUSTOM = "custom"
ZOOM_MIN = 25
ZOOM_MAX = 400
ZOOM_STEPS = (25, 50, 75, 100, 125, 150, 200, 300, 400)

PAGE_GAP_PX = 14
SPREAD_GAP_PX = 10
CANVAS_PAD_PX = 16
THUMB_W_PX = 96
DEFAULT_CACHE_BYTES = 64 * 1024 * 1024  # 64 MB máximo para imágenes rasterizadas


class PageImageCache:
    """Caché LRU de QImage acotada en bytes, separada de la caché de composición."""

    def __init__(self, max_bytes=DEFAULT_CACHE_BYTES):
        self.max_bytes = max(4 * 1024 * 1024, int(max_bytes))
        self._items = OrderedDict()
        self._bytes = 0

    @property
    def used_bytes(self):
        return self._bytes

    def __len__(self):
        return len(self._items)

    def get(self, key):
        item = self._items.get(key)
        if item is None:
            return None
        self._items.move_to_end(key)
        return item[0]

    def put(self, key, image):
        size = int(image.sizeInBytes()) if not image.isNull() else 0
        if key in self._items:
            _, old_size = self._items.pop(key)
            self._bytes -= old_size
        self._items[key] = (image, size)
        self._bytes += size
        while self._bytes > self.max_bytes and len(self._items) > 1:
            _, (_, evicted) = self._items.popitem(last=False)
            self._bytes -= evicted

    def drop_revision(self, keep_revision):
        stale = [k for k in self._items if k[0] != keep_revision]
        for k in stale:
            _, size = self._items.pop(k)
            self._bytes -= size

    def clear(self):
        self._items.clear()
        self._bytes = 0


def qimage_from_rgb(width, height, rgb_bytes, dpr=1.0):
    if width <= 0 or height <= 0 or not rgb_bytes:
        return QImage()
    img = QImage(rgb_bytes, width, height, width * 3, QImage.Format.Format_RGB888).copy()
    img.setDevicePixelRatio(max(1.0, float(dpr)))
    return img


class PdfDocumentSurface(QWidget):
    """Superficie virtualizada que dispone las páginas (individual, doble o continuo) y pinta caché + capas."""

    page_clicked = Signal(int, float, float, object)  # (page_index, x_pt, y_pt, Qt.MouseButton)
    page_double_clicked = Signal(int, float, float)
    nav_requested = Signal(str)  # "prev" | "next" | "first" | "last" | "zoom_in" | "zoom_out"
    visible_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMouseTracking(True)
        self.pages = []          # [PdfPageInfo]
        self.slots = []          # [(page_index, QRectF en px lógicos)]
        self.view_mode = VIEW_SINGLE
        self.current_page = 0
        self.scale = 1.0         # px lógicos por punto PDF
        self.dark = False
        self.revision = 0
        self.cache = PageImageCache()
        self.highlights = {}     # page_index -> [(QRectF en pt, QColor, border_only)]
        self.guide_drawer = None  # callable(painter, page_info, page_rect_px, scale)
        self.overlay_drawer = None  # callable(painter, page_info, page_rect_px, scale)
        self.message = ""
        self.colors = theme.colors(False)

    def set_theme(self, dark):
        self.dark = bool(dark)
        self.colors = theme.colors(self.dark)
        self.update()

    def set_document(self, revision, pages):
        self.revision = int(revision)
        self.pages = list(pages or ())
        self.current_page = max(0, min(self.current_page, len(self.pages) - 1)) if self.pages else 0
        self.cache.drop_revision(self.revision)
        self.message = ""
        self.relayout()

    def set_message(self, text):
        self.message = str(text or "")
        self.update()

    def spread_pages(self, page_index):
        """En doble página respeta portada independiente (pág. 0 sola), luego pares (1-2, 3-4, ...)."""
        count = len(self.pages)
        if not count:
            return []
        idx = max(0, min(page_index, count - 1))
        if idx == 0:
            return [0]
        left = idx if idx % 2 == 1 else idx - 1
        return [left, left + 1] if left + 1 < count else [left]

    def relayout(self, viewport_width=0):
        """Calcula las posiciones lógicas de las páginas mostradas sin rasterizarlas."""
        self.slots = []
        if not self.pages:
            self.setMinimumSize(max(240, viewport_width), 320)
            self.resize(max(240, viewport_width), 320)
            self.update()
            return

        scale = max(0.1, float(self.scale))
        pad = CANVAS_PAD_PX
        gap = PAGE_GAP_PX
        slots = []
        max_w = max(240, viewport_width)

        if self.view_mode == VIEW_SINGLE:
            info = self.pages[self.current_page]
            pw, ph = max(1.0, info.width_pt * scale), max(1.0, info.height_pt * scale)
            total_w = max(max_w, int(math.ceil(pw + 2 * pad)))
            x = (total_w - pw) / 2.0
            slots.append((self.current_page, QRectF(x, pad, pw, ph)))
            total_h = int(math.ceil(ph + 2 * pad))
        elif self.view_mode == VIEW_DOUBLE:
            pair = self.spread_pages(self.current_page)
            widths = [max(1.0, self.pages[i].width_pt * scale) for i in pair]
            heights = [max(1.0, self.pages[i].height_pt * scale) for i in pair]
            row_w = sum(widths) + (SPREAD_GAP_PX if len(pair) == 2 else 0)
            row_h = max(heights)
            total_w = max(max_w, int(math.ceil(row_w + 2 * pad)))
            x = (total_w - row_w) / 2.0
            for i, w, h in zip(pair, widths, heights):
                slots.append((i, QRectF(x, pad + (row_h - h) / 2.0, w, h)))
                x += w + SPREAD_GAP_PX
            total_h = int(math.ceil(row_h + 2 * pad))
        else:
            widths = [max(1.0, info.width_pt * scale) for info in self.pages]
            total_w = max(max_w, int(math.ceil(max(widths) + 2 * pad)))
            y = float(pad)
            for idx, info in enumerate(self.pages):
                pw, ph = max(1.0, info.width_pt * scale), max(1.0, info.height_pt * scale)
                x = (total_w - pw) / 2.0
                slots.append((idx, QRectF(x, y, pw, ph)))
                y += ph + gap
            total_h = int(math.ceil(y - gap + pad))

        self.slots = slots
        self.setFixedSize(max(1, total_w), max(1, total_h))
        self.update()

    def slot_for(self, page_index):
        for idx, rect in self.slots:
            if idx == page_index:
                return rect
        return None

    def visible_pages(self, viewport_rect):
        """Índices de páginas que intersecan con viewport_rect (en coordenadas del widget)."""
        if not self.slots:
            return []
        vp = QRectF(viewport_rect)
        return [idx for idx, rect in self.slots if rect.intersects(vp)]

    def cache_key(self, page_index, scale=None, dark=None):
        s = self.scale if scale is None else scale
        d = self.dark if dark is None else dark
        dpr = max(1.0, self.devicePixelRatioF())
        return (self.revision, int(page_index), round(s * dpr, 3), bool(d))

    def store_page_image(self, revision, page_index, physical_scale, dark, width, height, rgb_bytes):
        if revision != self.revision:
            return
        dpr = max(1.0, self.devicePixelRatioF())
        img = qimage_from_rgb(width, height, rgb_bytes, dpr=dpr)
        if not img.isNull():
            self.cache.put((int(revision), int(page_index), round(float(physical_scale), 3), bool(dark)), img)
            self.update()

    def _find_cached(self, page_index):
        exact = self.cache.get(self.cache_key(page_index))
        if exact is not None:
            return exact, True
        for (rev, idx, _sc, d), (img, _) in reversed(list(self.cache._items.items())):
            if rev == self.revision and idx == page_index and d == self.dark:
                return img, False
        return None, False

    def point_to_pdf(self, pos):
        """Convierte una posición en el widget a (page_index, x_pt, y_pt) o None."""
        pt = QPointF(pos)
        for idx, rect in self.slots:
            if rect.contains(pt):
                info = self.pages[idx]
                rx = (pt.x() - rect.left()) / max(1.0, rect.width())
                ry = (pt.y() - rect.top()) / max(1.0, rect.height())
                rot = info.rotation % 360
                if rot == 90:
                    x_pt, y_pt = ry * info.width_pt, (1.0 - rx) * info.height_pt
                elif rot == 180:
                    x_pt, y_pt = (1.0 - rx) * info.width_pt, (1.0 - ry) * info.height_pt
                elif rot == 270:
                    x_pt, y_pt = (1.0 - ry) * info.width_pt, rx * info.height_pt
                else:
                    x_pt, y_pt = rx * info.width_pt, ry * info.height_pt
                return idx, x_pt, y_pt
        return None

    def mouseReleaseEvent(self, event):
        hit = self.point_to_pdf(event.position())
        if hit is not None:
            self.page_clicked.emit(hit[0], hit[1], hit[2], event.button())
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self.point_to_pdf(event.position())
            if hit is not None:
                self.page_double_clicked.emit(hit[0], hit[1], hit[2])
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        mods = event.modifiers()
        if key in (Qt.Key.Key_PageDown, Qt.Key.Key_Right):
            self.nav_requested.emit("next")
            event.accept()
            return
        if key in (Qt.Key.Key_PageUp, Qt.Key.Key_Left):
            self.nav_requested.emit("prev")
            event.accept()
            return
        if key == Qt.Key.Key_Home:
            self.nav_requested.emit("first")
            event.accept()
            return
        if key == Qt.Key.Key_End:
            self.nav_requested.emit("last")
            event.accept()
            return
        if mods & Qt.KeyboardModifier.ControlModifier and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.nav_requested.emit("zoom_in")
            event.accept()
            return
        if mods & Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_Minus:
            self.nav_requested.emit("zoom_out")
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        bg = QColor(self.colors["bg"])
        painter.fillRect(event.rect(), bg)

        if not self.slots:
            painter.setPen(QColor(self.colors["muted"]))
            text = self.message or "Vista previa del PDF de salida"
            painter.drawText(self.rect().adjusted(20, 20, -20, -20),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
            painter.end()
            return

        clip = QRectF(event.rect())
        border_pen = QPen(QColor(self.colors["line"]), 1)
        paper_color = QColor(self.colors["sheet"] if self.dark else "#ffffff")
        muted_color = QColor(self.colors["muted"])

        for idx, rect in self.slots:
            if not rect.intersects(clip):
                continue
            painter.fillRect(rect.translated(2, 2), QColor(0, 0, 0, 32 if not self.dark else 65))
            painter.fillRect(rect, paper_color)

            img, _exact = self._find_cached(idx)
            if img is not None:
                painter.drawImage(rect, img)
            else:
                painter.setPen(muted_color)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"Dibujando página {idx + 1}…")

            if self.guide_drawer is not None:
                painter.save()
                self.guide_drawer(painter, self.pages[idx], rect, self.scale)
                painter.restore()

            for h_rect_pt, h_color, border_only in self.highlights.get(idx, ()):
                hr = QRectF(
                    rect.left() + h_rect_pt.x() * self.scale,
                    rect.top() + h_rect_pt.y() * self.scale,
                    max(4.0, h_rect_pt.width() * self.scale),
                    max(4.0, h_rect_pt.height() * self.scale),
                )
                painter.save()
                if not border_only:
                    fill = QColor(h_color)
                    fill.setAlpha(min(fill.alpha(), 58))
                    painter.fillRect(hr, fill)
                pen = QPen(QColor(h_color), 1.6)
                painter.setPen(pen)
                if border_only:
                    painter.drawRect(hr)
                else:
                    painter.drawLine(hr.bottomLeft(), hr.bottomRight())
                painter.restore()

            if self.overlay_drawer is not None:
                painter.save()
                self.overlay_drawer(painter, self.pages[idx], rect, self.scale)
                painter.restore()

            painter.setPen(border_pen)
            painter.drawRect(rect)

        painter.end()
