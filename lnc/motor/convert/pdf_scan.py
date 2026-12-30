"""Arreglos de la imagen de una página escaneada antes del OCR: papel desigual (sombra del lomo, manchas) y hoja torcida."""
import math

from PIL import Image, ImageChops, ImageFilter

UNEVEN = 60  # de 255: diferencia de claridad entre dos zonas del papel desde la que se iguala
# gris * 255 / papel, como resta de logaritmos: Pillow solo divide con ImageMath, excluido del .exe por CVE-2026-137940
STEPS = 255 / math.log(255 / 8)
LOGS = [round(STEPS * math.log(max(v, 8) / 8)) for v in range(256)]
TONES = [round(255 * math.exp((v - 255) / STEPS)) for v in range(256)]
SKEW = 0.7   # grados desde los que se endereza: por debajo, el OCR lee igual


def paper(gray):
    """El tono del papel en cada punto (imagen L pequeña): lo más claro de alrededor, sin las letras."""
    small = gray.reduce(max(1, gray.width // 200))
    return small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(4))


def even(gray):
    """La página con el papel igual de claro en todas partes; ella misma si ya lo era o es de letra clara sobre fondo oscuro."""
    if gray.reduce(8).resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)) < 60:
        return gray
    tone = paper(gray)
    marks = sorted(tone.tobytes())
    if marks[-len(marks) // 50] - marks[len(marks) // 50] < UNEVEN:
        return gray
    tone = tone.point(lambda v: max(v, 24)).resize(gray.size, Image.Resampling.BICUBIC)
    return ImageChops.subtract(gray.point(LOGS), tone.point(LOGS), 1, 255).point(TONES)


def edge(image):
    """El color del papel, para las esquinas que deja al aire una hoja enderezada."""
    small = image.reduce(8)
    tones = small.getcolors(small.width * small.height)
    return max(tones)[1]


def _rows(ink, angle):
    """Cuánto se distinguen los renglones de los blancos con la hoja girada angle grados."""
    lines = list(ink.rotate(angle).convert("F").resize((1, ink.height), Image.Resampling.BOX).getdata())
    return sum((a - b) ** 2 for a, b in zip(lines, lines[1:]))


def skew(gray):
    """Los grados que hay que girar la página para que sus renglones queden en horizontal; 0 si ya lo están o no hay."""
    small = gray.reduce(max(1, gray.width // 450))
    back = small.filter(ImageFilter.GaussianBlur(8))
    ink = ImageChops.difference(small, back).point(lambda v: 255 if v > 30 else 0)
    level = _rows(ink, 0)
    best = max(range(-12, 13), key=lambda a: _rows(ink, a))
    best = max((best + n / 4 for n in range(-3, 4)), key=lambda a: _rows(ink, a))
    return best if abs(best) >= SKEW and _rows(ink, best) > 1.3 * level else 0
