"""Qué bloque del libro abre cada página ya maquetada, buscando su texto en ella. Con eso va el EPUB a la par del original y
del PDF de salida."""
import re

from lnc.motor import convert


def match_key(text):
    """Texto para buscar un párrafo en una página dibujada: solo letras y cifras, en minúsculas (sin espacios,
    rayas ni comillas, que la tipografía cambia)."""
    return re.sub(r"\W+", "", text.translate(convert.PREVIEW_TABLE)).lower()


def page_firsts(pages, blocks, start, end):
    """Bloque de blocks[start:end] con que empieza cada página (el que sigue de la anterior si no empieza ninguno),
    buscando el texto de cada párrafo en las páginas, en orden."""
    firsts, k = [], start

    def where(j, text, alone, at):
        """(posición, avance) del bloque j en la página, detrás de at: un párrafo repetido («Ｒｅ：ゼロ…１» en
        奥付) no se toma por el de antes. Sin letras (un separador), corto («Sí.») o una ilustración sola: con lo
        de antes, sin avanzar. None si no está."""
        if blocks[j].kind == "image":
            return (at, 0) if alone else None
        probe = match_key(convert._plain(blocks[j]))[:16]
        if len(probe) < 6:
            return at, 0
        spot = text.find(probe, at)
        return (spot, 1) if spot >= 0 else None
    for page in pages:
        text = match_key(page.get_text())
        alone = not text and bool(page.get_image_info())  # una ilustración, sola en su página
        first, at = None, 0
        while k < end:
            spot = where(k, text, alone, at)
            if spot is None:  # uno que no se encuentra (quitado, renombrado): los de detrás
                k = next((j for j in range(k + 1, min(k + 9, end)) if (blocks[j].kind == "image" or len(
                    match_key(convert._plain(blocks[j]))) >= 6) and where(j, text, alone, at)), k)
                spot = where(k, text, alone, at)
                if spot is None:
                    break
            at = spot[0] + spot[1]
            first = k if first is None else first
            k += 1
            if alone and blocks[k - 1].kind == "image":  # una ilustración por página
                break
        firsts.append(first if first is not None else max(start, k - 1))
    return firsts


def page_with(firsts, k):
    """La página donde empieza el bloque k; si empieza a media página, la última que empieza antes."""
    return next((n for n, first in enumerate(firsts) if first == k),
                max((n for n, first in enumerate(firsts) if first <= k), default=0))
