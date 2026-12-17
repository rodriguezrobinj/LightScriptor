"""Batería de estrés extremo del motor de estructura de capítulos en PDF (grupos A–E)."""

import io
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from lnc.motor import convert
from lnc.motor.convert import pdf_ocr, pdf_title_art, structure
from tests.helpers import add_page, framed_pdf, jpeg, line, painted
from tests.test_pdf_title_art import (
    _banner_pixmap,
    _borderless_card,
    _draw_vector_text,
    _prose,
)

TMP = None


def _save_and_analyze(doc, name):
    path = TMP / f"{name}.pdf"
    with doc:
        doc.save(path)
    return convert.analyze(path)

FONT_BOLD = str(convert.FONT_DIR / "literata-700-normal.ttf")
FONT_REG = str(convert.FONT_DIR / "literata-400-normal.ttf")


def _titles(book):
    return [convert._plain(book.blocks[k]) for k in book.candidates]


def _prose_es(start_y=180, paragraphs=1):
    """Párrafos de prosa en español correcto con sangría y tildes."""
    lines = []
    y = start_y
    samples = [
        (
            "La viajera cruzó el valle silencioso antes de que cayera la noche.",
            "El viento movía los árboles antiguos junto al camino de piedra.",
            "Al fin divisó las luces cálidas de la posada en la colina.",
        ),
        (
            "Al abrir la puerta de madera, el aroma a pan recién hecho la envolvió.",
            "Un anciano levantó la vista desde la barra y le dedicó una sonrisa.",
            "Nadie en aquella aldea parecía preocupado por la tormenta cercana.",
        ),
        (
            "Después de cenar en silencio, subió las escaleras crujientes hasta su cuarto.",
            "Sobre la mesa descansaba un mapa arrugado con anotaciones en tinta azul.",
            "Sabía que el amanecer traería respuestas sobre el destino del reino.",
        ),
    ]
    for idx in range(paragraphs):
        a, b, c = samples[idx % len(samples)]
        lines.extend([
            (92, y, line(a, 57), 11, "cour"),
            (72, y + 14, line(b, 60), 11, "cour"),
            (72, y + 28, c, 11, "cour"),
        ])
        y += 52
    return lines


def _flat_box_card_jpeg(boxes, quality=60):
    """Portadilla ilustrada con fondo variado y recuadros lisos con texto, guardada con ruido JPEG."""
    w, h = 1000, 1400
    # Fondo texturizado (degradado con rayas suaves) para que solo los recuadros sean lisos.
    grad = Image.linear_gradient("L").resize((w, h))
    r = grad.point(lambda v: 40 + (v * 90) // 255)
    g = grad.point(lambda v: 55 + (v * 80) // 255)
    b = grad.point(lambda v: 95 + (v * 70) // 255)
    img = Image.merge("RGB", (r, g, b))
    draw = ImageDraw.Draw(img)
    for y in range(0, h, 18):
        draw.line([(0, y), (w, y + 8)], fill=(70, 90, 125), width=2)
    for (x0, y0, x1, y1), fill, text, size, ink in boxes:
        draw.rectangle([x0, y0, x1, y1], fill=fill)
        font = ImageFont.truetype(FONT_BOLD, size)
        draw.text((x0 + 18, (y0 + y1) // 2), text, fill=ink, font=font, anchor="lm")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def _shadowed_borderless_card(labels, dark=True, illustrated=False):
    """Portadilla SIN recuadros lisos: texto claro con sombra sobre degradado oscuro, o texto oscuro sobre
    fondo ilustrado con formas y contraste variado."""
    w, h = 900, 1260
    grad = Image.linear_gradient("L").resize((w, h))
    if dark:
        r = grad.point(lambda v: 18 + v // 7)
        g = grad.point(lambda v: 22 + v // 7)
        b = grad.point(lambda v: 44 + v // 6)
    else:
        r = grad.point(lambda v: 242 - v // 6)
        g = grad.point(lambda v: 234 - v // 6)
        b = grad.point(lambda v: 216 - v // 7)
    img = Image.merge("RGB", (r, g, b))
    draw = ImageDraw.Draw(img)
    if illustrated:
        # Formas ilustradas suaves de fondo sin formar cajas lisas alrededor del texto.
        draw.ellipse([50, 700, 520, 1180], fill=(185, 198, 170))
        draw.ellipse([380, 620, 860, 1120], fill=(176, 192, 210))
        draw.polygon([(0, 980), (450, 760), (900, 1020), (900, 1260), (0, 1260)], fill=(160, 178, 152))
    y = 360
    for text, size in labels:
        font = ImageFont.truetype(FONT_BOLD, size)
        if dark:
            # Sombra oscura desplazada bajo letra blanca.
            draw.text((174, y + 4), text, fill=(5, 6, 12), font=font)
            draw.text((170, y), text, fill=(250, 250, 255), font=font)
        else:
            draw.text((170, y), text, fill=(22, 20, 18), font=font)
        y += size + 36
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _gold_shadow_banner(lines_text, width=640, height=130):
    """Banner con letras doradas saturadas y sombra gris desplazada en 1–2 líneas (estilo Mitsuha)."""
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    step = height // max(1, len(lines_text))
    for idx, (text, size) in enumerate(lines_text):
        font = ImageFont.truetype(FONT_BOLD, size)
        y = idx * step + step // 2
        # Sombra gris desplazada (baja saturación, valor oscuro) y relleno dorado saturado.
        draw.text((28, y + 4), text, fill=(95, 95, 95), font=font, anchor="lm")
        draw.text((24, y), text, fill=(218, 165, 20), font=font, anchor="lm")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _text_strip_png(text, width=520, height=58, size=34, color=(20, 20, 20)):
    """Franja rasterizada de texto nítido sobre fondo blanco."""
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT_BOLD, size)
    draw.text((14, height // 2), text, fill=color, font=font, anchor="lm")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


# ============================================================================
# GRUPO A: Títulos en ilustraciones y gráficos
# ============================================================================


def test_stress_a_card_flat_boxes_jpeg_noise_accents_and_enie():
    """Portadillas con recuadros lisos, ruido JPEG y tildes/Ñ ('PRÓLOGO', 'CAPÍTULO 1', 'COMPAÑEROS', 'CAPÍTULO FINAL')."""
    card_pro = _flat_box_card_jpeg([
        ((160, 260, 470, 320), (235, 235, 235), "PRÓLOGO", 34, (20, 20, 20)),
        ((160, 326, 620, 386), (235, 235, 235), "EL SENDERO", 32, (20, 20, 20)),
    ], quality=60)
    card_ch1 = _flat_box_card_jpeg([
        ((160, 260, 500, 320), (235, 235, 235), "CAPÍTULO 1", 34, (20, 20, 20)),
        ((160, 326, 680, 386), (235, 235, 235), "COMPAÑEROS", 32, (20, 20, 20)),
    ], quality=58)
    card_fin = _flat_box_card_jpeg([
        ((160, 260, 560, 320), (235, 235, 235), "CAPÍTULO FINAL", 34, (20, 20, 20)),
        ((160, 326, 660, 386), (235, 235, 235), "AÑO NUEVO", 32, (20, 20, 20)),
    ], quality=58)

    doc = pymupdf.open()
    p1 = add_page(doc, 1, [])
    p1.insert_image(p1.rect, stream=card_pro, keep_proportion=False)
    add_page(doc, 2, _prose_es(140, 2))
    p3 = add_page(doc, 3, [])
    p3.insert_image(p3.rect, stream=card_ch1, keep_proportion=False)
    add_page(doc, 4, _prose_es(140, 2))
    p5 = add_page(doc, 5, [])
    p5.insert_image(p5.rect, stream=card_fin, keep_proportion=False)
    add_page(doc, 6, _prose_es(140, 2))

    # Portadillas directas con ruido JPEG y diacríticos.
    t_pro = convert.card_title(doc[0])
    t_ch1 = convert.card_title(doc[2])
    t_fin = convert.card_title(doc[4])
    assert t_pro == "Prólogo: El sendero", t_pro
    assert t_ch1 == "Capítulo 1: Compañeros", t_ch1
    assert t_fin == "Capítulo final: Año nuevo", t_fin

    # En libro completo: portada + 3 portadillas de capítulo (cada una antes de prosa).
    doc_full = pymupdf.open()
    cov = doc_full.new_page(width=595, height=842)
    cov.insert_image(cov.rect, stream=jpeg(300, 420), keep_proportion=False)
    for num, card in ((2, card_pro), (4, card_ch1), (6, card_fin)):
        pc = add_page(doc_full, num, [])
        pc.insert_image(pc.rect, stream=card, keep_proportion=False)
        add_page(doc_full, num + 1, _prose_es(140, 2))
    # Añadimos Epílogo en texto al final para anclar los bloques y comprobar que las 3 portadillas salen.
    add_page(doc_full, 8, [(72, 100, "Epílogo: Despedida", 20, "hebo")] + _prose_es(150, 2))

    book = _save_and_analyze(doc_full, "stress-a-portadillas-recuadro")
    titles = _titles(book)
    assert titles == [
        "Prólogo: El sendero",
        "Capítulo 1: Compañeros",
        "Capítulo final: Año nuevo",
        "Epílogo: Despedida",
    ], titles
    for idx in book.candidates[:3]:
        assert book.blocks[idx].opening == convert.HIDDEN_TITLE
        assert book.blocks[idx + 1].kind == "image"


def test_stress_a_borderless_cards_shadowed_and_illustrated_in_gap():
    """Portadilla sin recuadro (claro con sombra sobre degradado oscuro y oscuro sobre fondo ilustrado) en hueco."""
    variants = (
        ("sombra-oscuro", _shadowed_borderless_card([("CAPÍTULO 3", 46), ("El puente roto", 36)], dark=True)),
        ("ilustrado-claro", _shadowed_borderless_card(
            [("CAPÍTULO 3", 46), ("El puente roto", 36)], dark=False, illustrated=True)),
    )
    for label, stream in variants:
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose_es(150, 2))
        add_page(doc, 2, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose_es(150, 2))
        p3 = add_page(doc, 3, [])
        p3.insert_image(p3.rect, stream=stream, keep_proportion=False)
        add_page(doc, 4, _prose_es(140, 2))
        add_page(doc, 5, [(72, 100, "Capítulo 4: Final", 20, "hebo")] + _prose_es(150, 2))

        book = _save_and_analyze(doc, f"stress-a-sin-recuadro-{label}")
        titles = _titles(book)
        assert [structure.chapter_number(t) for t in titles] == [
            ("chapter", 1.0), ("chapter", 2.0), ("chapter", 3.0), ("chapter", 4.0),
        ], (label, titles)
        k3 = book.candidates[2]
        assert book.blocks[k3].page == 3 and book.blocks[k3].opening == convert.HIDDEN_TITLE
        assert book.blocks[k3 + 1].kind == "image" and book.blocks[k3 + 1].page == 3
        assert not [i for i in convert.quality_report(book) if i.kind == "gap"]


def test_stress_a_graphic_banner_with_without_bookmark_and_gold_shadow_two_lines():
    """Banner gráfico encima del primer párrafo CON y SIN marcador PDF, y texto dorado con sombra gris en 2 líneas."""
    # 1) CON marcador PDF: el marcador da el título y el banner se adjunta a title.image sin duplicar bloque imagen.
    doc_bm = pymupdf.open()
    p1 = add_page(doc_bm, 1, _prose_es(200, 2))
    p1.insert_image(pymupdf.Rect(150, 95, 440, 155), pixmap=_banner_pixmap("Capítulo 1: Alba"), keep_proportion=False)
    add_page(doc_bm, 2, [(72, 100, "Capítulo 2: Noche", 20, "hebo")] + _prose_es(150, 2))
    doc_bm.set_toc([[1, "Capítulo 1: Alba", 1], [1, "Capítulo 2: Noche", 2]])
    book_bm = _save_and_analyze(doc_bm, "stress-a-banner-con-marcador")
    assert _titles(book_bm) == ["Capítulo 1: Alba", "Capítulo 2: Noche"], _titles(book_bm)
    assert book_bm.blocks[book_bm.candidates[0]].image, "El banner debe quedar adjunto al título"
    assert not any(b.kind == "image" and b.page == 1 for b in book_bm.blocks)

    # 2) SIN marcador PDF + banner dorado con sombra gris en 2 líneas (recuperado en hueco y directo).
    gold_png = _gold_shadow_banner([("Capítulo 2:", 34), ("El arco dorado", 32)])
    doc_gold = pymupdf.open()
    add_page(doc_gold, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose_es(150, 2))
    p2 = add_page(doc_gold, 2, _prose_es(210, 2))
    p2.insert_image(pymupdf.Rect(140, 95, 455, 160), stream=gold_png, keep_proportion=False)
    add_page(doc_gold, 3, [(72, 100, "Capítulo 3: Ocaso", 20, "hebo")] + _prose_es(150, 2))
    book_gold = _save_and_analyze(doc_gold, "stress-a-banner-dorado-2-lineas")
    titles = _titles(book_gold)
    assert [structure.chapter_number(t) for t in titles] == [
        ("chapter", 1.0), ("chapter", 2.0), ("chapter", 3.0),
    ], titles
    assert "dorado" in titles[1].lower(), titles[1]


def test_stress_a_rasterized_text_strip_above_and_midpage_left_with_dash():
    """Franja rasterizada sobre prosa y a media página alineada a la izquierda con guion/adorno entre líneas."""
    top_strip = _text_strip_png("Capítulo 1: El inicio", width=460, height=52, size=30)
    mid_top = _text_strip_png("Capítulo 2", width=260, height=46, size=28)
    mid_dash = _text_strip_png("—", width=60, height=22, size=20)
    mid_sub = _text_strip_png("El valle oculto", width=360, height=46, size=28)

    doc = pymupdf.open()
    p1 = add_page(doc, 1, _prose_es(175, 2))
    # Centrada encima de la prosa, alto ~22 pt (entre 1*body y 3*body).
    p1.insert_image(pymupdf.Rect(175, 110, 420, 134), stream=top_strip, keep_proportion=False)

    # Página 2: prosa arriba, título rasterizado de 2 líneas alineado a la izquierda (x0=72) con guion en medio,
    # y más prosa debajo.
    p2 = add_page(doc, 2, _prose_es(110, 1) + _prose_es(330, 1))
    p2.insert_image(pymupdf.Rect(72, 200, 210, 222), stream=mid_top, keep_proportion=False)
    p2.insert_image(pymupdf.Rect(278, 228, 316, 240), stream=mid_dash, keep_proportion=False)
    p2.insert_image(pymupdf.Rect(72, 244, 260, 266), stream=mid_sub, keep_proportion=False)

    book = _save_and_analyze(doc, "stress-a-franjas-raster")
    titles = _titles(book)
    assert [structure.chapter_number(t) for t in titles] == [("chapter", 1.0), ("chapter", 2.0)], titles
    assert "valle oculto" in titles[1].lower(), titles[1]
    assert not any(b.kind == "break" and b.page == 2 for b in book.blocks), [
        b for b in book.blocks if b.kind == "break"
    ]


def test_stress_a_vector_titles_and_dense_vector_page_performance():
    """Títulos vectoriales en cabecera y portadilla + página con >500 trazos vectoriales (<0.5 s, 0 falsos)."""
    doc = pymupdf.open()
    p1 = add_page(doc, 1, _prose_es(180, 2))
    _draw_vector_text(p1, pymupdf.Rect(140, 95, 450, 132), "Capítulo 1: El bosque", fontsize=20)
    p2 = add_page(doc, 2, [])
    _draw_vector_text(p2, pymupdf.Rect(140, 310, 450, 347), "Capítulo 2: El puente", fontsize=20)
    p3 = add_page(doc, 3, _prose_es(140, 2))
    # Página con 650 trazos vectoriales pequeños (ilustración/trama densa).
    p4 = add_page(doc, 4, _prose_es(450, 1))
    shape = p4.new_shape()
    for k in range(650):
        x = 60 + (k % 26) * 18
        y = 90 + (k // 26) * 13
        shape.draw_rect(pymupdf.Rect(x, y, x + 9, y + 10))
        shape.finish(color=None, fill=(0.2, 0.2, 0.2))
    shape.commit()

    drawings_p4 = p4.get_drawings()
    assert len(drawings_p4) >= 650
    t0 = perf_counter()
    bands = pdf_title_art.vector_title_bands(p4, drawings_p4, [], 11, ())
    elapsed = perf_counter() - t0
    assert elapsed < 0.5, f"vector_title_bands tardó {elapsed:.3f}s"
    assert bands == [], bands

    book = _save_and_analyze(doc, "stress-a-vectorial-denso")
    titles = _titles(book)
    assert [structure.chapter_number(t) for t in titles] == [("chapter", 1.0), ("chapter", 2.0)], titles
    assert not any(b.kind == "heading" and b.page == 4 for b in book.blocks)


def test_stress_a_ocr_corrupted_numbering_renumber_and_gap_context():
    """OCR con numeración corrupta ('3)'->'31', '39, 49, 41'->'40', '49, 58'->'50') en _renumber y en hueco."""
    assert pdf_ocr._renumber(["Capítulo 3): El paso"]) == ["Capítulo 31: El paso"]
    assert pdf_ocr._renumber(["Capítulo 39: Uno", "Capítulo 49: Dos", "Capítulo 41: Tres"]) == [
        "Capítulo 39: Uno", "Capítulo 40: Dos", "Capítulo 41: Tres",
    ]
    assert pdf_ocr._renumber(["Capítulo 49: Uno", "Capítulo 58: Dos"]) == [
        "Capítulo 49: Uno", "Capítulo 50: Dos",
    ]

    # En contexto de hueco: 30 -> [banner '3)'] -> 32; 39 -> [banner '49'] -> 41; y 49 -> [banner '58'] -> 51.
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capítulo 30: Inicio", 20, "hebo")] + _prose_es(150, 1))
    p2 = add_page(doc, 2, _prose_es(200, 1))
    p2.insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap("Capitulo 3): El paso"), keep_proportion=False)
    add_page(doc, 3, [(72, 100, "Capítulo 32: Mitad", 20, "hebo")] + _prose_es(150, 1))
    add_page(doc, 4, [(72, 100, "Capítulo 39: Antes", 20, "hebo")] + _prose_es(150, 1))
    p5 = add_page(doc, 5, _prose_es(200, 1))
    p5.insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap("Capitulo 49: El cruce"), keep_proportion=False)
    add_page(doc, 6, [(72, 100, "Capítulo 41: Después", 20, "hebo")] + _prose_es(150, 1))
    add_page(doc, 7, [(72, 100, "Capítulo 49: Cima", 20, "hebo")] + _prose_es(150, 1))
    p8 = add_page(doc, 8, _prose_es(200, 1))
    p8.insert_image(pymupdf.Rect(160, 90, 420, 142), pixmap=_banner_pixmap("Capitulo 58: El ocaso"), keep_proportion=False)
    add_page(doc, 9, [(72, 100, "Capítulo 51: Alba final", 20, "hebo")] + _prose_es(150, 1))

    # Forzamos exactamente la lectura OCR corrupta en los banners de págs. 2, 5 y 8 para probar la corrección
    # determinista en contexto de hueco (sin depender de si Tesseract lee '3)' bien o mal).
    real_image_title = pdf_ocr._image_title

    def fake_image_title(page, box):
        if page.number == 1:
            return "Capitulo 3): El paso"
        if page.number == 4:
            return "Capitulo 49: El cruce"
        if page.number == 7:
            return "Capitulo 58: El ocaso"
        return real_image_title(page, box)

    with patch.object(pdf_ocr, "_image_title", side_effect=fake_image_title):
        book = _save_and_analyze(doc, "stress-a-ocr-corrupto-hueco")

    titles = _titles(book)
    nums = [structure.chapter_number(t) for t in titles]
    assert nums == [
        ("chapter", 30.0), ("chapter", 31.0), ("chapter", 32.0),
        ("chapter", 39.0), ("chapter", 40.0), ("chapter", 41.0),
        ("chapter", 49.0), ("chapter", 50.0), ("chapter", 51.0),
    ], titles
    assert not [i for i in convert.quality_report(book) if i.kind == "gap"]


def test_stress_a_illegible_calligraphy_visual_chaos_reports_gap_cleanly():
    """Límite genuino offline: caligrafía ilegible sobre caos visual en un hueco no inventa capítulos falsos,
    produce un EPUB válido y emite el aviso 'gap' en quality_report."""
    # Construimos una imagen de caos visual (trazos cruzados, ruido alto y garabatos sin texto legible).
    img = Image.new("RGB", (600, 840), (35, 25, 45))
    draw = ImageDraw.Draw(img)
    for k in range(0, 600, 9):
        draw.line([(k, 0), (600 - k, 840)], fill=((k * 7) % 255, (k * 13) % 255, (k * 19) % 255), width=3)
    for y in range(0, 840, 11):
        draw.line([(0, y), (600, 840 - y)], fill=((y * 5) % 255, (y * 11) % 255, (y * 3) % 255), width=2)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=45)

    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose_es(150, 2))
    add_page(doc, 2, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose_es(150, 2))
    p3 = add_page(doc, 3, [])
    p3.insert_image(p3.rect, stream=buf.getvalue(), keep_proportion=False)
    add_page(doc, 4, _prose_es(140, 2))
    add_page(doc, 5, [(72, 100, "Capítulo 4: Final", 20, "hebo")] + _prose_es(150, 2))

    book = _save_and_analyze(doc, "stress-a-caos-ilegible")
    assert _titles(book) == ["Capítulo 1: Alba", "Capítulo 2: Niebla", "Capítulo 4: Final"], _titles(book)
    assert not any(b.kind == "heading" and b.page == 3 for b in book.blocks)
    gaps = [i for i in convert.quality_report(book) if i.kind == "gap"]
    assert len(gaps) == 1 and "Falta el capítulo 3" in gaps[0].problem, gaps
    out = TMP / "stress-a-caos-ilegible.epub"
    convert.write_epub(book, [(k, convert._plain(book.blocks[k])) for k in book.candidates], out)
    assert convert.check_epub(out) == []


# ============================================================================
# GRUPO B: Trampas anti-falso-positivo
# ============================================================================


def test_stress_b_anti_false_positive_art_logo_spread_rotation_and_cropbox():
    """Mapa con carteles, lámina con onomatopeyas, logo repetido, lámina doble, rotación 90/180/270 y cropbox."""
    # Mapa con carteles en recuadros lisos (NO etiqueta de capítulo).
    map_img = _flat_box_card_jpeg([
        ((120, 200, 460, 260), (240, 235, 220), "REINO DEL NORTE", 28, (25, 25, 25)),
        ((520, 560, 860, 620), (240, 235, 220), "PUERTO DE ARENA", 28, (25, 25, 25)),
        ((200, 920, 520, 980), (240, 235, 220), "BOSQUE OSCURO", 28, (25, 25, 25)),
    ], quality=75)
    # Lámina con onomatopeyas grandes.
    sfx_img = _shadowed_borderless_card([("¡ZAS!", 64), ("¡BOOM!", 60), ("¡CLANG!", 54)], dark=True)
    # Logo repetido en todas las páginas.
    logo_pix = painted(160, 28, (240, 240, 240), (10, 4, 150, 24, (30, 60, 120)))
    logo_bytes = logo_pix.tobytes("png")
    # Lámina doble apaisada sin texto de capítulo.
    spread_bytes = jpeg(800, 500)

    doc = pymupdf.open()
    # Pág. 1: Capítulo 1 + prosa + logo.
    p1 = add_page(doc, 1, [(72, 100, "Capítulo 1: Inicio", 20, "hebo")] + _prose_es(150, 2))
    p1.insert_image(pymupdf.Rect(220, 55, 375, 78), stream=logo_bytes)
    # Pág. 2: Mapa ilustrado dentro de un hueco (Cap 1 -> Cap 3).
    p2 = add_page(doc, 2, [])
    p2.insert_image(p2.rect, stream=map_img, keep_proportion=False)
    # Pág. 3: Lámina con onomatopeyas dentro del mismo hueco.
    p3 = add_page(doc, 3, [])
    p3.insert_image(p3.rect, stream=sfx_img, keep_proportion=False)
    # Pág. 4: Lámina doble apaisada sin texto de capítulo.
    p4 = doc.new_page(width=842, height=595)
    p4.insert_image(p4.rect, stream=spread_bytes, keep_proportion=False)
    # Pág. 5: Capítulo 3 + prosa + logo + cropbox != mediabox.
    p5 = add_page(doc, 5, [(72, 120, "Capítulo 3: Frontera", 20, "hebo")] + _prose_es(170, 2))
    p5.insert_image(pymupdf.Rect(220, 55, 375, 78), stream=logo_bytes)
    p5.set_cropbox(pymupdf.Rect(20, 20, 575, 825))
    # Págs. 6, 7, 8: páginas rotadas 90°, 180° y 270° con prosa y logo.
    sentinels = [
        "Rotación noventa grados conserva toda la prosa.",
        "Rotación ciento ochenta conserva toda la prosa.",
        "Rotación doscientos setenta conserva toda la prosa.",
    ]
    for idx, (rot, sent) in enumerate(zip((90, 180, 270), sentinels), start=6):
        pr = add_page(doc, idx, [
            (92, 150, sent, 11, "cour"),
            (72, 164, line("El sendero sigue firme sin perder una sola palabra.", 60), 11, "cour"),
            (72, 178, "Todo permanece legible.", 11, "cour"),
        ])
        pr.insert_image(pymupdf.Rect(220, 55, 375, 78), stream=logo_bytes)
        pr.set_rotation(rot)

    book = _save_and_analyze(doc, "stress-b-trampas-y-geometria")
    assert _titles(book) == ["Capítulo 1: Inicio", "Capítulo 3: Frontera"], _titles(book)
    assert not any(b.kind == "heading" and b.page in (2, 3, 4, 6, 7, 8) for b in book.blocks), [
        (b.page, b.html) for b in book.blocks if b.kind == "heading"
    ]
    full_text = " ".join(convert._plain(b) for b in book.blocks if b.kind == "p")
    for sent in sentinels:
        assert sent in full_text, f"Se perdió texto en página rotada: {sent}"
    assert "posada en la colina" in full_text


# ============================================================================
# GRUPO C: Conflictos entre fuentes
# ============================================================================


def test_stress_c_incomplete_and_shifted_bookmarks():
    """Marcadores incompletos (faltan intermedios y finales) y desplazados ±1 página."""
    doc = pymupdf.open()
    # 1: Prólogo (marcado en pág. 1).
    add_page(doc, 1, [(72, 100, "Prólogo: Alba", 20, "hebo")] + _prose_es(150, 2))
    # 2: página en blanco antes de Cap. 1 (marcador apunta a 2, título real en 3 -> desplazado -1).
    add_page(doc, 2, [])
    add_page(doc, 3, [(72, 100, "Capítulo 1: Sendero", 20, "hebo")] + _prose_es(150, 2))
    # 4: Cap. 2 sin marcador (intermedio faltante).
    add_page(doc, 4, [(72, 100, "Capítulo 2: Niebla", 20, "hebo")] + _prose_es(150, 2))
    # 5: Cap. 3 (título real en 5, pero el marcador apunta a 6 -> desplazado +1).
    add_page(doc, 5, [(72, 100, "Capítulo 3: Puente", 20, "hebo")] + _prose_es(150, 2))
    add_page(doc, 6, _prose_es(140, 2))
    # 7: ilustración previa antes de Cap. 4 (marcador apunta a 7, título real en 8 -> desplazado -1).
    p7 = add_page(doc, 7, [])
    p7.insert_image(p7.rect, stream=jpeg(300, 420), keep_proportion=False)
    add_page(doc, 8, [(72, 100, "Capítulo 4: Torre", 20, "hebo")] + _prose_es(150, 2))
    # 9: Epílogo sin marcador (final faltante).
    add_page(doc, 9, [(72, 100, "Epílogo: Regreso", 20, "hebo")] + _prose_es(150, 2))

    doc.set_toc([
        [1, "Prólogo: Alba", 1],
        [1, "Capítulo 1: Sendero", 2],   # apunta a pág. en blanco previa (real en 3)
        [1, "Capítulo 3: Puente", 6],    # apunta a pág. posterior (real en 5)
        [1, "Capítulo 4: Torre", 7],     # apunta a ilustración previa (real en 8)
    ])

    book = _save_and_analyze(doc, "stress-c-marcadores-incompletos-desplazados")
    assert _titles(book) == [
        "Prólogo: Alba",
        "Capítulo 1: Sendero",
        "Capítulo 2: Niebla",
        "Capítulo 3: Puente",
        "Capítulo 4: Torre",
        "Epílogo: Regreso",
    ], _titles(book)
    # Sin duplicados de Cap. 3 en pág. 6.
    assert [book.blocks[k].page for k in book.candidates] == [1, 3, 4, 5, 8, 9], [
        (book.blocks[k].page, convert._plain(book.blocks[k])) for k in book.candidates
    ]


def test_stress_c_truncated_bookmark_with_double_spaced_multiline_title():
    """Marcador truncado + título real partido en 2–3 líneas a doble espacio."""
    doc = pymupdf.open()
    # Título de 3 líneas a doble espacio (salto de 44 pt con letra de 18 pt > 2 * 18) y marcador truncado.
    add_page(doc, 1, [
        (72, 100, "Capítulo 1: La batalla", 18, "hebo"),
        (72, 144, "de los antiguos", 18, "hebo"),
        (72, 188, "dioses del norte", 18, "hebo"),
    ] + _prose_es(245, 2))
    # Título de 2 líneas a doble espacio con marcador truncado a la primera mitad.
    add_page(doc, 2, [
        (72, 100, "Capítulo 2: El juramento", 18, "hebo"),
        (72, 144, "de la espada silenciosa", 18, "hebo"),
    ] + _prose_es(210, 2))
    doc.set_toc([
        [1, "Capítulo 1: La batalla de los", 1],
        [1, "Capítulo 2: El juramento", 2],
    ])

    book = _save_and_analyze(doc, "stress-c-marcador-truncado-doble-espacio")
    assert _titles(book) == [
        "Capítulo 1: La batalla de los antiguos dioses del norte",
        "Capítulo 2: El juramento de la espada silenciosa",
    ], _titles(book)
    # No deben quedar fragmentos sueltos del título como subtítulos falsos.
    all_headings = [convert._plain(b) for b in book.blocks if b.kind == "heading"]
    assert all_headings == _titles(book), all_headings


def test_stress_c_multipage_toc_ads_english_dup_divergent_and_empty_bookmarks():
    """Índice multipágina (continuación solo enlaces) con subtítulos sangrados, publicidad, índice duplicado en
    inglés, traducción divergente y marcadores vacíos ('Cover', 'Table of Contents', 'Insert', 'Title Page')."""
    doc = pymupdf.open()
    # 1: Portada (Cover)
    p1 = doc.new_page(width=595, height=842)
    p1.insert_image(p1.rect, stream=jpeg(300, 420), keep_proportion=False)
    # 2: Insert (solo ilustración)
    p2 = add_page(doc, 2, [])
    p2.insert_image(p2.rect, stream=jpeg(300, 420), keep_proportion=False)
    # 3: Title Page (solo ilustración)
    p3 = add_page(doc, 3, [])
    p3.insert_image(p3.rect, stream=jpeg(300, 420), keep_proportion=False)
    # 4: Índice página 1 con subtítulo sangrado y publicidad dentro del índice.
    p4 = add_page(doc, 4, [
        (72, 100, "Contenido", 20, "hebo"),
        (72, 145, "Capítulo 1: El alba .......... 7", 11, "helv"),
        (105, 165, "El lado de Alba .......... 7", 11, "helv"),
        (72, 185, "Capítulo 2: La bruma .......... 8", 11, "helv"),
        (72, 205, "PATREON.COM/GRUPO .......... 99", 11, "helv"),
    ])
    # 5: Índice página 2 (continuación solo enlaces LINK_GOTO, sin "Contenido" ni puntos).
    p5 = add_page(doc, 5, [
        (72, 110, "Capítulo 3: El eco", 11, "helv"),
        (105, 130, "El lado de Selene", 11, "helv"),
        (72, 150, "Capítulo 4: Thousand Tricks", 11, "helv"),
    ])
    # 6: Índice duplicado en inglés (sin título "Contents", 3+ coincidencias con el índice -> no crea capítulos).
    add_page(doc, 6, [
        (72, 110, "Capítulo 1: El alba", 11, "helv"),
        (72, 130, "Capítulo 2: La bruma", 11, "helv"),
        (72, 150, "Capítulo 3: El eco", 11, "helv"),
        (72, 170, "Capítulo 4: Thousand Tricks", 11, "helv"),
    ])
    # 7..10: Capítulos reales (Cap. 4 con traducción divergente 'Mil trucos' en tamaño cuerpo!).
    add_page(doc, 7, [
        (72, 100, "Capítulo 1: El alba", 20, "hebo"),
    ] + _prose_es(145, 1) + [
        (72, 235, "El lado de Alba", 20, "hebo"),
    ] + _prose_es(275, 1))
    add_page(doc, 8, [(72, 100, "Capítulo 2: La bruma", 20, "hebo")] + _prose_es(145, 2))
    add_page(doc, 9, [
        (72, 100, "Capítulo 3: El eco", 20, "hebo"),
    ] + _prose_es(145, 1) + [
        (72, 235, "El lado de Selene", 20, "hebo"),
    ] + _prose_es(275, 1))
    add_page(doc, 10, [
        (72, 100, "Capítulo 4: Mil trucos", 11, "hebo"),
    ] + _prose_es(145, 2))

    # Añadir enlaces GOTO reales a todas las líneas de pág. 5 (0-indexed targets: 8, 8, 9).
    p5 = doc[4]
    p5.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(68, 98, 280, 114), "page": 8})
    p5.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(100, 118, 280, 134), "page": 8})
    p5.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(68, 138, 300, 154), "page": 9})

    doc.set_toc([
        [1, "Cover", 1],
        [1, "Insert", 2],
        [1, "Title Page", 3],
        [1, "Table of Contents", 4],
        [1, "Capítulo 1: El alba", 7],
        [1, "Capítulo 2: La bruma", 8],
        [1, "Capítulo 3: El eco", 9],
        [1, "Capítulo 4: Thousand Tricks", 10],
    ])

    book = _save_and_analyze(doc, "stress-c-toc-multipagina-y-vacios")
    assert _titles(book) == [
        "Capítulo 1: El alba",
        "Capítulo 2: La bruma",
        "Capítulo 3: El eco",
        "Capítulo 4: Mil trucos",
    ], _titles(book)
    # Subtítulos sangrados presentes como heading fuera de candidates.
    subs = [convert._plain(b) for k, b in enumerate(book.blocks) if b.kind == "heading" and k not in book.candidates]
    assert "El lado de Alba" in subs and "El lado de Selene" in subs, subs
    # Publicidad dentro del índice no aparece como heading ni candidato.
    assert not any("PATREON" in convert._plain(b).upper() for b in book.blocks if b.kind == "heading")
    # Marcadores vacíos descartados en dropped_titles (Insert y Title Page tienen imagen detrás).
    dropped_names = [convert._plain(b) for _, b in book.dropped_titles]
    assert "Insert" in dropped_names and "Title Page" in dropped_names, dropped_names
    assert not any(t in _titles(book) for t in ("Cover", "Table of Contents", "Insert", "Title Page"))


# ============================================================================
# GRUPO D: Jerarquía y falsos positivos
# ============================================================================


def test_stress_d_separated_labels_and_broken_small_caps():
    """Etiquetas separadas en 1–3 líneas ('» Capítulo 1 «', 'CAPÍTULO UNO:', 'Historia corta adicional') y
    versalitas dañadas (BROKEN_SMALL_CAPS)."""
    doc = pymupdf.open()
    # 1: '» Capítulo 1 «' + nombre en 2 líneas (total 3 líneas).
    add_page(doc, 1, [
        (220, 100, "» Capítulo 1 «", 18, "hebo"),
        (190, 128, "El sendero", 18, "hebo"),
        (185, 154, "de las sombras", 18, "hebo"),
    ] + _prose_es(200, 1))
    # 2: 'CAPÍTULO UNO:' + nombre debajo.
    add_page(doc, 2, [
        (72, 100, "CAPÍTULO UNO:", 18, "hebo"),
        (72, 126, "El pacto inicial", 18, "hebo"),
    ] + _prose_es(175, 1))
    # 3: 'Historia corta adicional' separada verticalmente de 'Juego de rol de mesa' en la misma página.
    add_page(doc, 3, [
        (72, 100, "Historia corta adicional", 18, "hebo"),
        (72, 180, "Juego de rol de mesa", 18, "hebo"),
    ] + _prose_es(230, 1))
    book_no_bm = _save_and_analyze(doc, "stress-d-etiquetas-separadas")
    assert _titles(book_no_bm) == [
        "Capítulo 1: El sendero de las sombras",
        "CAPÍTULO UNO: El pacto inicial",
        "Historia corta adicional: Juego de rol de mesa",
    ], _titles(book_no_bm)

    # Versalitas dañadas (BROKEN_SMALL_CAPS) reparadas con el marcador del PDF (requiere fuente Unicode completa).
    doc_sc = pymupdf.open()
    p1 = add_page(doc_sc, 1, _prose_es(210, 1))
    lib_font = pymupdf.Font(fontfile=str(convert.FONT_DIR / "liberation-400-normal.ttf"))
    writer = pymupdf.TextWriter(p1.rect)
    corrupt = "C\u0135\u01d9\u0198\u01f5\u01fc\u01af\u01c8 2"
    writer.append(((p1.rect.width - lib_font.text_length(corrupt, fontsize=14)) / 2, 110), corrupt, lib_font, 14)
    writer.write_text(p1)
    name_sc = "El pacto antiguo"
    nx = (p1.rect.width - pymupdf.get_text_length(name_sc, fontname="hebo", fontsize=18)) / 2
    p1.insert_text((nx, 136), name_sc, fontsize=18, fontname="hebo")
    doc_sc.set_toc([[1, "Capítulo 2: El pacto antiguo", 1]])
    book_sc = _save_and_analyze(doc_sc, "stress-d-versalitas-danadas")
    assert _titles(book_sc) == ["Capítulo 2: El pacto antiguo"], _titles(book_sc)


def test_stress_d_subtitles_pov_sizes_and_repetitive_subparts():
    """Subtítulos POV del tamaño del cuerpo (con y sin marcador nivel 2), subtítulos por tamaño menor (20/36 y 14/18),
    apartados repetitivos ('Parte 1', 'Parte 2', 'Acto 1', '2') vs 'Parte uno: Nombre'."""
    # A) Subtítulos POV del tamaño del cuerpo CON marcador nivel 2 (enseña firma de 'El lado de Beretta')
    # y 'Historia extra: ...' del tamaño del cuerpo en negrita.
    doc_pov = pymupdf.open()
    add_page(doc_pov, 1, [
        (72, 100, "Capítulo 1: Alba", 20, "hebo"),
    ] + _prose_es(145, 1) + [
        (72, 225, "El lado de Beretta", 11, "hebo"),
    ] + _prose_es(255, 1) + [
        (72, 335, "El lado de Selene", 11, "hebo"),
    ] + _prose_es(365, 1))
    add_page(doc_pov, 2, [
        (72, 100, "Capítulo 2: Noche", 20, "hebo"),
    ] + _prose_es(145, 1) + [
        (72, 225, "El lado de Kaito", 11, "hebo"),
    ] + _prose_es(255, 1) + [
        (72, 335, "Historia extra: Tarde tranquila", 11, "hebo"),
    ] + _prose_es(365, 1))
    doc_pov.set_toc([
        [1, "Capítulo 1: Alba", 1],
        [2, "El lado de Beretta", 1],
        [2, "El lado de Selene", 1],
        [1, "Capítulo 2: Noche", 2],
    ])
    book_pov = _save_and_analyze(doc_pov, "stress-d-pov-con-marcador")
    assert _titles(book_pov) == ["Capítulo 1: Alba", "Capítulo 2: Noche"], _titles(book_pov)
    subs_pov = [convert._plain(b) for k, b in enumerate(book_pov.blocks) if b.kind == "heading" and k not in book_pov.candidates]
    for expected_sub in ("El lado de Beretta", "El lado de Selene", "El lado de Kaito", "Historia extra: Tarde tranquila"):
        assert expected_sub in subs_pov, (expected_sub, subs_pov)

    # B) SIN marcadores: POV justo bajo capítulo + 'Historia extra:' + tamaños menores (20 bajo 36 y 14 bajo 18)
    # + apartados repetitivos ('Parte 1', 'Parte 2', 'Acto 1', '2' en negrita) vs 'Parte uno: La sombra'.
    doc_nb = pymupdf.open()
    add_page(doc_nb, 1, [
        (72, 100, "Capítulo 1: Alba", 36, "hebo"),
        (72, 148, "El lado de Beretta", 20, "hebo"),
    ] + _prose_es(185, 1) + [
        (72, 265, "Parte 1", 16, "hebo"),
    ] + _prose_es(295, 1) + [
        (72, 375, "Parte 2", 16, "hebo"),
    ] + _prose_es(405, 1) + [
        (72, 485, "Historia extra: Una tarde", 11, "hebo"),
    ] + _prose_es(515, 1))
    add_page(doc_nb, 2, [
        (72, 100, "Capítulo 2: Noche", 36, "hebo"),
    ] + _prose_es(145, 1) + [
        (72, 225, "Parte 1", 16, "hebo"),
    ] + _prose_es(255, 1) + [
        (72, 335, "2", 11, "hebo"),
    ] + _prose_es(365, 1) + [
        (72, 445, "Acto 1", 16, "hebo"),
    ] + _prose_es(475, 1) + [
        (72, 555, "El lado de Selene", 20, "hebo"),
    ] + _prose_es(590, 1))
    add_page(doc_nb, 3, [
        (72, 100, "Parte uno: La sombra", 36, "hebo"),
    ] + _prose_es(145, 1) + [
        (72, 225, "Acto 1", 16, "hebo"),
    ] + _prose_es(255, 1) + [
        (72, 335, "2", 11, "hebo"),
    ] + _prose_es(365, 1))
    book_nb = _save_and_analyze(doc_nb, "stress-d-jerarquia-sin-marcador")
    assert _titles(book_nb) == [
        "Capítulo 1: Alba",
        "Capítulo 2: Noche",
        "Parte uno: La sombra",
    ], _titles(book_nb)
    subs_nb = [convert._plain(b) for k, b in enumerate(book_nb.blocks) if b.kind == "heading" and k not in book_nb.candidates]
    for s in ("El lado de Beretta", "Parte 1", "Parte 2", "Historia extra: Una tarde", "2", "Acto 1", "El lado de Selene"):
        assert s in subs_nb, (s, subs_nb)

    # C) Subtítulo 14 pt bajo capítulos de 18 pt (78% <= 80%).
    doc_14 = pymupdf.open()
    add_page(doc_14, 1, [
        (72, 100, "Capítulo 1: Inicio", 18, "hebo"),
    ] + _prose_es(140, 1) + [
        (72, 220, "1. Pantalla de estado", 14, "hebo"),
    ] + _prose_es(250, 1))
    add_page(doc_14, 2, [(72, 100, "Capítulo 2: Cierre", 18, "hebo")] + _prose_es(140, 1))
    book_14 = _save_and_analyze(doc_14, "stress-d-14-bajo-18")
    assert _titles(book_14) == ["Capítulo 1: Inicio", "Capítulo 2: Cierre"], _titles(book_14)
    assert any(b.kind == "heading" and convert._plain(b) == "1. Pantalla de estado" for b in book_14.blocks)


def test_stress_d_unlabeled_chapters_before_chapter_zero_vs_front_matter():
    """Capítulo sin palabra clave con prosa abundante antes de 'Capítulo 0' vs preliminares ('Sinopsis',
    'Personajes', 'Glosario', 'Créditos')."""
    doc = pymupdf.open()

    def long_prose(start_y, repeats):
        out, y = [], start_y
        for idx in range(repeats):
            out.append((92, y, line(f"Parrafo extenso numero {idx + 1} con narracion detallada del viaje.", 58), 11, "cour"))
            out.append((72, y + 14, line("Las sombras cubrian el sendero mientras avanzaban sin descanso.", 60), 11, "cour"))
            out.append((72, y + 28, line("Cada paso los acercaba un poco mas a la fortaleza del norte.", 60), 11, "cour"))
            out.append((72, y + 42, "El silencio era absoluto.", 11, "cour"))
            y += 62
        return out

    # Preliminares con bastante texto (NO deben ser candidatos).
    add_page(doc, 1, [(72, 100, "Sinopsis", 20, "hebo")] + long_prose(140, 9))
    add_page(doc, 2, [(72, 100, "Personajes", 20, "hebo")] + long_prose(140, 9))
    add_page(doc, 3, [(72, 100, "Glosario", 20, "hebo")] + long_prose(140, 9))
    add_page(doc, 4, [(72, 100, "Créditos", 20, "hebo")] + long_prose(140, 9))
    # Capítulos sin palabra clave con prosa abundante (>= 1500 letras) antes de Capítulo 0.
    add_page(doc, 5, [(72, 100, "El despertar del alba", 20, "hebo")] + long_prose(140, 9))
    add_page(doc, 6, long_prose(100, 4))
    add_page(doc, 7, [(72, 100, "La torre de cristal", 20, "hebo")] + long_prose(140, 9))
    add_page(doc, 8, long_prose(100, 4))
    # Capítulo 0 tardío.
    add_page(doc, 9, [(72, 100, "Capítulo 0: El origen", 20, "hebo")] + _prose_es(145, 2))

    book = _save_and_analyze(doc, "stress-d-sin-clave-vs-preliminares")
    assert _titles(book) == [
        "El despertar del alba",
        "La torre de cristal",
        "Capítulo 0: El origen",
    ], _titles(book)


def test_stress_d_traps_shouts_frames_repeat_columns_tables_ads_vs_epilogue():
    """Trampas: gritos ('¡BOOOOOOM!'), diálogos cortos ('¡VAN!'), ventana de estado en recuadro, portadilla repetida,
    dos columnas, tabla con cabeceras en negrita, publicidad con enlaces vs Epílogo con URL legítima."""
    doc = pymupdf.open()
    # 1: Índice para activar in_contents con entrada corta 'Van' y comprobar que '¡VAN!' NO entra.
    add_page(doc, 1, [
        (72, 100, "Contenido", 20, "hebo"),
        (72, 140, "Capítulo 1: Inicio .......... 2", 11, "helv"),
        (72, 160, "Van .......... 2", 11, "helv"),
        (72, 180, "Capítulo 2: El encuentro .......... 4", 11, "helv"),
        (72, 200, "Epílogo: El regreso .......... 6", 11, "helv"),
    ])
    # 2: Capítulo 1 + grito en negrita + diálogo corto '¡VAN!' + ventana de estado en recuadro con cabeceras grandes
    # + línea destacada sangrada 'Título obtenido: ...'.
    p2 = add_page(doc, 2, [
        (72, 95, "Capítulo 1: Inicio", 20, "hebo"),
    ] + _prose_es(130, 1) + [
        (250, 205, "¡BOOOOOOM!", 16, "hebo"),
        (92, 235, "¡VAN!", 11, "cour"),
        (96, 262, "Título obtenido: Viajero del Alba", 13, "hebo"),
        # Dentro del recuadro (80, 290, 520, 410): cabeceras grandes que NO son títulos.
        (100, 315, "Estado", 16, "hebo"),
        (100, 335, "Nivel: 15", 11, "cour"),
        (100, 365, "Habilidades", 16, "hebo"),
        (100, 385, "Espada rápida, Lectura de aura", 11, "cour"),
    ] + _prose_es(435, 1))
    # Dibujar marco rectangular alrededor de la ventana de estado.
    for r in ((80, 290, 520, 292), (80, 408, 520, 410), (80, 290, 82, 410), (518, 290, 520, 410)):
        p2.draw_rect(pymupdf.Rect(r), color=None, fill=(0, 0, 0), width=0)

    # 3: Portadilla de Capítulo 2 con etiqueta debajo del nombre + pág. 4 repitiendo el título antes del texto.
    add_page(doc, 3, [
        (140, 140, "El encuentro", 20, "hebo"),
        (140, 420, "Capítulo 2", 30, "hebo"),
    ])
    add_page(doc, 4, [
        (72, 100, "Capítulo 2", 18, "hebo"),
        (72, 126, "El encuentro", 18, "hebo"),
    ] + _prose_es(170, 2))

    # 5: Dos columnas con título común encima + tabla en cuadrícula con cabeceras en negrita.
    p5_lines = [(72, 95, "Capítulo 3: Crónica doble", 20, "hebo")]
    for idx in range(12):
        y = 140 + idx * 34
        p5_lines.append((72, y, f"Columna izquierda línea {idx + 1} del relato.", 10.5, "cour"))
        p5_lines.append((315, y, f"Columna derecha línea {idx + 1} del relato.", 10.5, "cour"))
    # Tabla en la parte inferior con cabeceras en negrita.
    p5_lines.extend([
        (82, 600, "Atributo", 11, "hebo"), (262, 600, "Valor", 11, "hebo"),
        (82, 626, "Fuerza", 11, "cour"), (262, 626, "42", 11, "cour"),
        (82, 652, "Agilidad", 11, "cour"), (262, 652, "38", 11, "cour"),
    ])
    p5 = add_page(doc, 5, p5_lines)
    for y in (584, 610, 636, 662):
        p5.draw_line((72, y), (450, y), color=(0, 0, 0), width=1)
    for x in (72, 250, 450):
        p5.draw_line((x, 584), (x, 662), color=(0, 0, 0), width=1)

    # 6: Epílogo con prosa (>= 4 párrafos) y UNA URL legítima + sección final de publicidad en la misma página.
    p6_lines = [(72, 95, "Epílogo: El regreso", 20, "hebo")]
    epilogue_paras = [
        "Muchas gracias por leer este volumen completo.",
        "El equipo trabajó durante meses en cada escena.",
        "Avances en https://revista.ejemplo.org/obra actual.",
        "Esperamos reencontrarnos en la próxima entrega.",
        "Gracias nuevamente por el apoyo a la historia.",
    ]
    y = 140
    for ep in epilogue_paras:
        p6_lines.extend([
            (92, y, ep, 11, "cour"),
            (72, y + 14, line("Seguimos avanzando con entusiasmo en cada capítulo nuevo.", 60), 11, "cour"),
            (72, y + 28, "Hasta pronto.", 11, "cour"),
        ])
        y += 56
    p6_lines.extend([
        (72, 460, "Redes del grupo", 20, "hebo"),
        (92, 495, "Síguenos en https://discord.gg/ejemplo y Patreon.", 11, "cour"),
    ])
    add_page(doc, 6, p6_lines)

    book = _save_and_analyze(doc, "stress-d-trampas-y-epilogo")
    titles = _titles(book)
    assert titles == [
        "Capítulo 1: Inicio",
        "Capítulo 2: El encuentro",
        "Capítulo 3: Crónica doble",
        "Epílogo: El regreso",
        "Redes del grupo",
    ], titles
    all_headings = [convert._plain(b) for b in book.blocks if b.kind == "heading"]
    for trap in ("¡BOOOOOOM!", "¡VAN!", "Estado", "Habilidades", "Título obtenido: Viajero del Alba",
                 "Atributo", "Valor"):
        assert trap not in all_headings, (trap, all_headings)
    # Publicidad propuesta: solo 'Redes del grupo', nunca 'Epílogo: El regreso'.
    proposed = [convert._plain(book.blocks[k]) for k in convert.link_sections(book)]
    assert proposed == ["Redes del grupo"], proposed
    # El Epílogo conserva todos sus párrafos.
    epi_idx = titles.index("Epílogo: El regreso")
    epi_start = book.candidates[epi_idx]
    epi_end = book.candidates[epi_idx + 1]
    epi_text = " ".join(convert._plain(b) for b in book.blocks[epi_start + 1:epi_end] if b.kind == "p")
    assert "revista.ejemplo.org" in epi_text and "próxima entrega" in epi_text


# ============================================================================
# GRUPO E: Entradas hostiles sin crash y con degradación limpia
# ============================================================================


def test_stress_e_hostile_geometry_no_tounicode_and_exotic_or_corrupt_images():
    """Rotación, cropbox desplazado, fuente sin /ToUnicode, imágenes CMYK, 1-bit, RGBA y stream corrupto."""
    # Construimos imágenes exóticas en memoria.
    cmyk_buf = io.BytesIO()
    Image.new("CMYK", (120, 160), (20, 80, 140, 10)).save(cmyk_buf, "JPEG")
    cmyk_bytes = cmyk_buf.getvalue()

    mono_buf = io.BytesIO()
    Image.new("1", (120, 160), 1).save(mono_buf, "PNG")
    mono_bytes = mono_buf.getvalue()

    rgba_img = Image.new("RGBA", (120, 160), (40, 120, 200, 160))
    rgba_buf = io.BytesIO()
    rgba_img.save(rgba_buf, "PNG")
    rgba_bytes = rgba_buf.getvalue()

    doc = pymupdf.open()
    # Pág. 1: Capítulo 1 + prosa normal + cropbox desplazado + rotación 90°.
    p1 = add_page(doc, 1, [(72, 110, "Capítulo 1: Resistencia", 20, "hebo")] + _prose_es(160, 2))
    p1.set_cropbox(pymupdf.Rect(15, 20, 580, 820))
    p1.set_rotation(90)

    # Pág. 2: fuente TTF incrustada a la que luego quitaremos /ToUnicode.
    p2 = add_page(doc, 2, _prose_es(220, 1))
    p2.insert_font(fontname="sinuni", fontfile=FONT_REG)
    p2.insert_text((72, 120), "Texto con fuente sin tabla Unicode", fontsize=11, fontname="sinuni")

    # Pág. 3: CMYK, 1-bit y RGBA con alfa en páginas de lámina + prosa.
    p3 = add_page(doc, 3, [(72, 100, "Capítulo 2: Imágenes", 20, "hebo")] + _prose_es(520, 1))
    p3.insert_image(pymupdf.Rect(72, 150, 210, 330), stream=cmyk_bytes)
    p3.insert_image(pymupdf.Rect(230, 150, 368, 330), stream=mono_bytes)
    p3.insert_image(pymupdf.Rect(388, 150, 526, 330), stream=rgba_bytes)

    # Pág. 4: imagen cuyo stream corromperemos tras guardar en memoria.
    p4 = add_page(doc, 4, _prose_es(520, 1))
    p4.insert_image(pymupdf.Rect(120, 140, 470, 440), stream=jpeg(200, 200))

    raw = doc.tobytes()
    doc.close()

    # Manipular xrefs: quitar /ToUnicode de la fuente incrustada y corromper el stream de la imagen de pág. 4.
    hostile = pymupdf.open("pdf", raw)
    removed_tounicode = False
    for xref in range(1, hostile.xref_length()):
        if hostile.xref_get_key(xref, "Type")[1] == "/Font" and hostile.xref_get_key(xref, "ToUnicode")[0] != "null":
            hostile.xref_set_key(xref, "ToUnicode", "null")
            removed_tounicode = True
    assert removed_tounicode, "No se encontró /ToUnicode para eliminar"

    p4_imgs = hostile[3].get_images()
    assert p4_imgs, "Falta la imagen de pág. 4 para corromper"
    corrupt_xref = p4_imgs[0][0]
    hostile.update_stream(corrupt_xref, b"\xff\xd8\xff\xe0CORRUPT_JPEG_STREAM_DATA_XYZ", compress=False)
    hostile.xref_set_key(corrupt_xref, "Filter", "/DCTDecode")

    path = TMP / "stress-e-hostil.pdf"
    hostile.save(path)
    hostile.close()

    book = convert.analyze(path)
    assert _titles(book) == ["Capítulo 1: Resistencia", "Capítulo 2: Imágenes"], _titles(book)
    full_text = " ".join(convert._plain(b) for b in book.blocks if b.kind == "p")
    assert "posada en la colina" in full_text


def test_stress_e_hostile_outlines_edge_pdfs_and_missing_tessdata():
    """Outlines con página -1 y fuera de rango, PDF de 1 página, PDF sin capítulos, PDF solo con títulos gráficos
    y ausencia de tessdata sin excepción ni stderr de Tesseract."""
    # 1) Marcadores con página -1 (sin destino) y fuera de rango (manipulando /Outlines por xref).
    doc_out = pymupdf.open()
    add_page(doc_out, 1, [(72, 100, "Capítulo 1: Único", 20, "hebo")] + _prose_es(150, 2))
    add_page(doc_out, 2, _prose_es(140, 2))
    doc_out.set_toc([[1, "Capítulo 1: Único", 1], [1, "Sin destino", 2]])
    # Manipulamos el segundo item del outline para quitarle /Dest (página -1) y añadimos un tercero fuera de rango.
    cat_xref = doc_out.pdf_catalog()
    outlines_ref = doc_out.xref_get_key(cat_xref, "Outlines")[1]
    outlines_xref = int(outlines_ref.split()[0])
    last_ref = doc_out.xref_get_key(outlines_xref, "Last")[1]
    last_xref = int(last_ref.split()[0])
    doc_out.xref_set_key(last_xref, "Dest", "null")
    doc_out.xref_set_key(last_xref, "A", "null")
    # Añadir un nodo hermano con destino a una página inexistente / objeto roto.
    bad_xref = doc_out.get_new_xref()
    doc_out.update_object(
        bad_xref,
        f"<< /Title (Fuera de rango) /Parent {outlines_xref} 0 R /Prev {last_xref} 0 R /Dest [9999 0 R /XYZ 0 0 0] >>",
    )
    doc_out.xref_set_key(last_xref, "Next", f"{bad_xref} 0 R")
    doc_out.xref_set_key(outlines_xref, "Last", f"{bad_xref} 0 R")
    doc_out.xref_set_key(outlines_xref, "Count", "3")
    raw_toc = doc_out.get_toc()
    assert any(p <= 0 or p > 2 for _, _, p in raw_toc), raw_toc
    book_out = _save_and_analyze(doc_out, "stress-e-outlines-invalidos")
    assert _titles(book_out) == ["Capítulo 1: Único"], _titles(book_out)

    # 2) PDF de 1 página.
    doc_one = pymupdf.open()
    add_page(doc_one, 1, [(72, 100, "Capítulo 1: Breve", 20, "hebo")] + _prose_es(150, 1))
    book_one = _save_and_analyze(doc_one, "stress-e-una-pagina")
    assert _titles(book_one) == ["Capítulo 1: Breve"], _titles(book_one)

    # 3) PDF sin ningún capítulo (solo prosa en 2 páginas).
    doc_none = pymupdf.open()
    add_page(doc_none, 1, _prose_es(140, 2))
    add_page(doc_none, 2, _prose_es(140, 2))
    book_none = _save_and_analyze(doc_none, "stress-e-sin-capitulos")
    assert book_none.candidates == [], _titles(book_none)
    assert any("posada en la colina" in convert._plain(b) for b in book_none.blocks)

    # 4) PDF solo con títulos gráficos (ningún heading de texto en todo el PDF: vector + franja + portadilla).
    doc_art = pymupdf.open()
    p1 = add_page(doc_art, 1, _prose_es(180, 2))
    _draw_vector_text(p1, pymupdf.Rect(140, 95, 450, 132), "Capítulo 1: Vectorial", fontsize=20)
    p2 = add_page(doc_art, 2, _prose_es(180, 2))
    p2.insert_image(pymupdf.Rect(170, 105, 425, 130),
                    stream=_text_strip_png("Capítulo 2: Franja", width=420, height=50, size=30),
                    keep_proportion=False)
    p3 = add_page(doc_art, 3, [])
    p3.insert_image(p3.rect, stream=_flat_box_card_jpeg([
        ((160, 260, 500, 320), (235, 235, 235), "CAPÍTULO 3", 34, (20, 20, 20)),
        ((160, 326, 620, 386), (235, 235, 235), "PORTADILLA", 32, (20, 20, 20)),
    ], quality=70), keep_proportion=False)
    add_page(doc_art, 4, _prose_es(150, 2))
    book_art = _save_and_analyze(doc_art, "stress-e-solo-titulos-graficos")
    assert [structure.chapter_number(t) for t in _titles(book_art)] == [
        ("chapter", 1.0), ("chapter", 2.0), ("chapter", 3.0),
    ], _titles(book_art)

    # 5) Ausencia de tessdata: sin excepción, sin invocación a Tesseract/stderr, sin capítulos inventados.
    doc_noocr = pymupdf.open()
    add_page(doc_noocr, 1, [(72, 100, "Capítulo 1: Alba", 20, "hebo")] + _prose_es(150, 1))
    p2 = add_page(doc_noocr, 2, [])
    p2.insert_image(p2.rect, pixmap=_borderless_card([("CAPÍTULO 2", 22), ("Oculto", 18)], dark=True),
                    keep_proportion=False)
    add_page(doc_noocr, 3, [(72, 100, "Capítulo 3: Cierre", 20, "hebo")] + _prose_es(150, 1))
    empty_tess = TMP / "sin-tessdata-stress"
    empty_tess.mkdir(exist_ok=True)
    with patch.object(pdf_ocr, "OCR_DIR", empty_tess), patch.object(
        pymupdf.Pixmap, "pdfocr_tobytes", side_effect=AssertionError("No debe invocar Tesseract sin tessdata")
    ):
        book_noocr = _save_and_analyze(doc_noocr, "stress-e-sin-tessdata")
    assert _titles(book_noocr) == ["Capítulo 1: Alba", "Capítulo 3: Cierre"], _titles(book_noocr)
    assert any(i.kind == "gap" for i in convert.quality_report(book_noocr))
