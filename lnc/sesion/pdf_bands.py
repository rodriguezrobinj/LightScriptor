"""Fondo y texto de las franjas del PDF en modo oscuro."""

import pymupdf
from PIL import Image, ImageChops
from pymupdf import mupdf


class _BandLayer(mupdf.FzDevice2):
    """Reproduce la decoración o los glifos originales, respetando los recortes del PDF."""

    def __init__(self, target, text, ink):
        super().__init__()
        self.target = target.m_internal
        self.ink = ink
        operations = ("clip_path", "clip_stroke_path", "clip_text", "clip_stroke_text", "clip_image_mask",
                      "pop_clip", "begin_group", "end_group", "begin_mask", "end_mask")
        if text:
            self.use_virtual_fill_text()
            self.use_virtual_stroke_text()
        else:
            operations += ("fill_image", "fill_image_mask", "fill_path", "stroke_path", "fill_shade")
        for name in operations:
            getattr(self, "use_virtual_" + name)()
            call = getattr(mupdf._mupdf, "ll_fz_" + name)
            setattr(self, name, lambda ctx, *args, fn=call: fn(target.m_internal, *args))

    def _paint(self, fn, args, space, color, alpha, params):
        rgb = mupdf.ll_fz_device_rgb()
        components = mupdf.ll_fz_convert_color(space, color, rgb, None, params)[:3]
        if max(components) - min(components) > .02:
            fn(self.target, *args, space, color, alpha, params)
            return
        # El color de tinta se aplica antes del suavizado, incluso en negritas de relleno y trazo.
        fn(self.target, *args, rgb, self.ink, alpha, params)

    def fill_text(self, ctx, text, ctm, space, color, alpha, params):
        self._paint(mupdf._mupdf.ll_fz_fill_text, (text, ctm), space, color, alpha, params)

    def stroke_text(self, ctx, text, stroke, ctm, space, color, alpha, params):
        self._paint(mupdf._mupdf.ll_fz_stroke_text, (text, stroke, ctm), space, color, alpha, params)


def draw_dark_band(pix, drawing, matrix, box, sheet, ink):
    """Compone el fondo por separado para que el blanco nunca se mezcle con los bordes del texto."""
    # Mismo espacio y separaciones que DisplayList.get_pixmap para evitar conversiones ICC adicionales.
    band = pymupdf.Pixmap("raw", mupdf.fz_new_pixmap_with_bbox(
        pymupdf.csRGB.this, mupdf.FzIrect(*box), mupdf.FzSeparations(), 0))
    band.clear_with(255)
    color = mupdf.new_floats(3)
    try:
        for i, shift in enumerate((16, 8, 0)):
            mupdf.floats_setitem(color, i, ((ink >> shift) & 255) / 255)
        for text in (False, True):
            target = mupdf.fz_new_draw_device(pymupdf.JM_matrix_from_py(matrix), band.this)
            layer = _BandLayer(target, text, color)
            try:
                clip = pymupdf.Rect(box) / matrix
                mupdf.fz_run_display_list(drawing.this, layer, mupdf.FzMatrix(), mupdf.FzRect(*clip), mupdf.FzCookie())
            finally:
                mupdf.fz_close_device(layer)
                mupdf.fz_close_device(target)
            if not text:
                art = pymupdf.Pixmap(band, 0)
                band.invert_irect()
                band.tint_with(sheet, ink)
                _restore_band_colors(band, art, box)
        pix.copy(band, box)
    finally:
        mupdf.delete_floats(color)


def _restore_band_colors(pix, art, box):
    """Conserva los adornos de color y deja el papel y la tinta neutra con el tema del lector."""
    def crop(source):
        part = pymupdf.Pixmap(pymupdf.csRGB, box, False)
        part.copy(source, box)
        return Image.frombytes("RGB", (box.width, box.height), part.samples)

    original = crop(art)
    r, g, b = original.split()
    light = ImageChops.lighter(ImageChops.lighter(r, g), b)
    dark = ImageChops.darker(ImageChops.darker(r, g), b)
    mask = ImageChops.subtract(light, dark).point(lambda v: min(255, v * 5))
    mixed = Image.composite(original, crop(pix), mask)
    part = pymupdf.Pixmap(pymupdf.csRGB, box.width, box.height, mixed.tobytes(), False)
    part.set_origin(box.x0, box.y0)
    pix.copy(part, box)
