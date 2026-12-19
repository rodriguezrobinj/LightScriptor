"""Prueba de tortura de mega-volumen combinado (58 páginas) de principio a fin."""

import textwrap
from time import perf_counter

import pymupdf

from lnc.motor import convert
from lnc.motor.convert import structure
from tests.helpers import jpeg
from tests.test_pdf_structure_stress import (
    FONT_BOLD,
    FONT_REG,
    _flat_box_card_jpeg,
    _gold_shadow_banner,
    _shadowed_borderless_card,
    _text_strip_png,
)
from tests.test_pdf_title_art import _draw_vector_text

TMP = None

# Banco de vocabulario en español correcto (tildes y puntuación) para generar párrafos únicos sin avisos de calidad.
_PLACES = (
    "el valle silencioso", "la colina nevada", "el sendero de piedra", "la plaza mayor",
    "el muelle antiguo", "la biblioteca central", "el puente colgante", "la torre del vigía",
    "el jardín interior", "la muralla norte", "el bosque de abetos", "la posada del camino",
    "el mercado cubierto", "la galería de cristal", "el patio empedrado", "el mirador alto",
)
_ACTIONS = (
    "caminó con paso sereno mientras el viento movía las hojas secas",
    "observó el horizonte despejado con una calma casi solemne",
    "revisó sus notas antiguas antes de cruzar el umbral de madera",
    "escuchó el rumor constante del río que descendía desde la sierra",
    "guardó el cuaderno encuadernado dentro de su mochila de viaje",
    "contempló el reflejo de las nubes sobre el agua tranquila",
    "siguió las huellas frescas que bordeaban el muro de granito",
    "se detuvo un instante para ajustar la hebilla de su capa gris",
    "repasó en silencio cada detalle del mapa trazado a tinta",
    "encendió una linterna pequeña cuando las sombras se alargaron",
    "luego intercambió un gesto amable con los vecinos que abrían sus tiendas",  # «y intercambió» sería «e»
    "midió la distancia restante hasta la puerta principal de la ciudad",
)
_FOLLOWS = (
    "Ningún ruido extraño alteraba la quietud de aquella tarde templada.",
    "La luz suave del atardecer teñía los tejados con tonos cálidos.",
    "Todo indicaba que la travesía avanzaba sin contratiempos graves.",
    "El aire fresco anunciaba un cambio de estación muy esperado.",
    "A lo lejos se distinguían las campanas lentas de la torre vieja.",
    "Cada conversación en el camino aportaba una pista valiosa.",
    "La serenidad del paisaje ofrecía un breve respiro tras tantas horas.",
    "Con decisión renovada, continuó la marcha hacia el destino fijado.",
    "Las farolas recién encendidas guiaban el paso por la calle estrecha.",
    "Solo quedaba mantener la atención despierta hasta el amanecer.",
)
_ACTORS = ("Elena", "Mateo", "Lucía", "Tomás", "Sofía", "Diego", "Clara", "Andrés")


def _unique_paragraph(seed):
    """Genera un párrafo único y correcto en español (sin errores ortográficos ni frases repetidas)."""
    actor = _ACTORS[seed % len(_ACTORS)]
    place = _PLACES[(seed * 3 + seed // len(_ACTORS)) % len(_PLACES)]
    action = _ACTIONS[(seed * 5 + 1) % len(_ACTIONS)]
    follow = _FOLLOWS[(seed * 7 + 2) % len(_FOLLOWS)]
    tag = f"Jornada {seed + 1}: " if seed % 4 == 0 else ""
    return f"{tag}{actor} recorrió {place} y {action}. {follow}"


def _wrap_paragraph(text, width=60):
    """Envuelve text en líneas de Courier con la primera línea sangrada (x=92) y el resto al margen (x=72)."""
    lines = textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False)
    return lines


def _add_shell(doc, number, header_section):
    """Crea una página A4 con encabezado cambiante por sección y pie numérico."""
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 40), f"Crónica del Alba · {header_section} | {number}", fontsize=10, fontname="helv")
    page.insert_text((72, 815), f"Edición del Norte   {number}", fontsize=10, fontname="helv")
    return page


def _write_paragraphs(page, start_y, count, seed_box, seeded):
    """Escribe count párrafos con sangría francesa normal (primera línea x=92) y registra cada texto sembrado."""
    y = start_y
    for _ in range(count):
        text = _unique_paragraph(seed_box[0])
        seed_box[0] += 1
        seeded.append(text)
        wrapped = _wrap_paragraph(text, width=58)
        for idx, ln in enumerate(wrapped):
            x = 92 if idx == 0 else 72
            page.insert_text((x, y), ln, fontsize=11, fontname="cour")
            y += 14
        y += 12
    return y


def test_megavolume_combined_58_pages_end_to_end():
    """Mega-volumen sintético de 58 páginas que combina todas las fuentes, títulos gráficos, trampas y salidas."""
    doc = pymupdf.open()
    seed = [0]
    seeded_paragraphs = []

    # --- Pág. 1: Portada ---
    p1 = doc.new_page(width=595, height=842)
    p1.insert_image(p1.rect, stream=jpeg(400, 580), keep_proportion=False)

    # --- Pág. 2: Créditos preliminares (sin enlaces, metadatos limpios) ---
    p2 = _add_shell(doc, 2, "Créditos")
    p2.insert_text((72, 120), "Crónica del Alba", fontsize=22, fontname="hebo")
    p2.insert_text((72, 165), "Autor: Elena Vidal", fontsize=11, fontname="cour")
    p2.insert_text((72, 185), "Traducción al español: Taller del Norte", fontsize=11, fontname="cour")
    p2.insert_text((72, 205), "Ilustración: Marcos Soler", fontsize=11, fontname="cour")

    # --- Págs. 3–4: Índice impreso multipágina (pág. 4 continuación solo enlaces LINK_GOTO) ---
    p3 = _add_shell(doc, 3, "Contenido")
    p3.insert_text((72, 100), "Contenido", fontsize=20, fontname="hebo")
    toc_p3 = [
        (72, 145, "Prólogo: El sendero del norte .......... 5"),
        (72, 168, "Capítulo 1: El umbral del norte .......... 10"),
        (108, 191, "El lado de Alba .......... 12"),
        (108, 214, "El lado de Beretta .......... 16"),
        (72, 237, "Capítulo 2: La torre del vigía .......... 20"),
        (72, 260, "Capítulo 3: El puente de piedra .......... 29"),
    ]
    for x, y, txt in toc_p3:
        p3.insert_text((x, y), txt, fontsize=11, fontname="helv")

    p4 = _add_shell(doc, 4, "Contenido")
    toc_p4 = [
        (72, 110, "Capítulo 4: El bosque de cristal", 37),
        (72, 134, "Capítulo 5: La ciudad sumergida", 45),
        (72, 158, "Epílogo: El regreso al valle", 53),
    ]
    for x, y, txt, _ in toc_p4:
        p4.insert_text((x, y), txt, fontsize=11, fontname="helv")

    # --- Págs. 5–9: Prólogo (5 páginas) ---
    for num in range(5, 10):
        p = _add_shell(doc, num, "Prólogo")
        y = 145
        if num == 5:
            p.insert_text((72, 100), "Prólogo: El sendero del norte", fontsize=20, fontname="hebo")
        _write_paragraphs(p, y, 5, seed, seeded_paragraphs)

    # --- Págs. 10–19: Capítulo 1 con subtítulos POV, apartados repetitivos y ventana de estado ---
    for num in range(10, 20):
        p = _add_shell(doc, num, "Capítulo 1")
        if num == 10:
            p.insert_text((72, 100), "Capítulo 1: El umbral del norte", fontsize=20, fontname="hebo")
            _write_paragraphs(p, 145, 5, seed, seeded_paragraphs)
        elif num == 11:
            p.insert_text((72, 100), "Parte 1", fontsize=16, fontname="hebo")
            _write_paragraphs(p, 140, 5, seed, seeded_paragraphs)
        elif num == 12:
            y = _write_paragraphs(p, 110, 2, seed, seeded_paragraphs)
            p.insert_text((72, y + 18), "El lado de Alba", fontsize=16, fontname="hebo")
            _write_paragraphs(p, y + 52, 3, seed, seeded_paragraphs)
        elif num == 14:
            y = _write_paragraphs(p, 110, 2, seed, seeded_paragraphs)
            # Ventana de estado en recuadro con encabezados grandes (NO deben ser títulos).
            top = y + 10
            p.insert_text((100, top + 25), "Estado", fontsize=16, fontname="hebo")
            p.insert_text((100, top + 45), "Nivel: 18", fontsize=11, fontname="cour")
            p.insert_text((100, top + 75), "Habilidades", fontsize=16, fontname="hebo")
            p.insert_text((100, top + 95), "Lectura serena, Brújula del alba", fontsize=11, fontname="cour")
            bot = top + 115
            for r in ((80, top, 520, top + 2), (80, bot - 2, 520, bot),
                      (80, top, 82, bot), (518, top, 520, bot)):
                p.draw_rect(pymupdf.Rect(r), color=None, fill=(0, 0, 0), width=0)
            _write_paragraphs(p, bot + 28, 2, seed, seeded_paragraphs)
        elif num == 15:
            p.insert_text((72, 100), "Parte 2", fontsize=16, fontname="hebo")
            _write_paragraphs(p, 140, 5, seed, seeded_paragraphs)
        elif num == 16:
            y = _write_paragraphs(p, 110, 2, seed, seeded_paragraphs)
            p.insert_text((72, y + 18), "El lado de Beretta", fontsize=16, fontname="hebo")
            _write_paragraphs(p, y + 52, 3, seed, seeded_paragraphs)
        else:
            _write_paragraphs(p, 110, 5, seed, seeded_paragraphs)

    # --- Págs. 20–28: Capítulo 2 con banner gráfico dorado con sombra + apartados repetitivos ---
    banner_ch2 = _gold_shadow_banner([("Capítulo 2:", 34), ("La torre del vigía", 30)])
    for num in range(20, 29):
        p = _add_shell(doc, num, "Capítulo 2")
        if num == 20:
            p.insert_image(pymupdf.Rect(140, 95, 455, 160), stream=banner_ch2, keep_proportion=False)
            _write_paragraphs(p, 200, 4, seed, seeded_paragraphs)
        elif num == 22:
            p.insert_text((72, 100), "Parte 1", fontsize=16, fontname="hebo")
            _write_paragraphs(p, 140, 5, seed, seeded_paragraphs)
        elif num == 26:
            p.insert_text((72, 100), "Parte 2", fontsize=16, fontname="hebo")
            _write_paragraphs(p, 140, 5, seed, seeded_paragraphs)
        else:
            _write_paragraphs(p, 110, 5, seed, seeded_paragraphs)

    # --- Págs. 29–37: Capítulo 3 SOLO en portadilla ilustrada SIN recuadro (recuperado por hueco) ---
    card_ch3 = _shadowed_borderless_card([("CAPÍTULO 3", 46), ("El puente de piedra", 34)], dark=True)
    p29 = _add_shell(doc, 29, "Capítulo 3")
    p29.insert_image(p29.rect, stream=card_ch3, keep_proportion=False)
    for num in range(30, 38):
        p = _add_shell(doc, num, "Capítulo 3")
        _write_paragraphs(p, 110, 5, seed, seeded_paragraphs)

    # --- Págs. 38–45: Capítulo 4 con título vectorial (curvas sin spans ni imagen) ---
    for num in range(38, 46):
        p = _add_shell(doc, num, "Capítulo 4")
        if num == 38:
            _draw_vector_text(p, pymupdf.Rect(110, 95, 485, 134), "Capítulo 4: El bosque de cristal", fontsize=19)
            _write_paragraphs(p, 175, 4, seed, seeded_paragraphs)
        else:
            _write_paragraphs(p, 110, 5, seed, seeded_paragraphs)

    # --- Págs. 46–53: Capítulo 5 con texto rasterizado + mapa trampa en pág. 49 ---
    strip_ch5 = _text_strip_png("Capítulo 5: La ciudad sumergida", width=560, height=52, size=28)
    decoy_map = _flat_box_card_jpeg([
        ((140, 220, 460, 280), (240, 235, 220), "MAR INTERIOR", 28, (25, 25, 25)),
        ((480, 620, 820, 680), (240, 235, 220), "PUERTO NORTE", 28, (25, 25, 25)),
    ], quality=75)
    for num in range(46, 54):
        p = _add_shell(doc, num, "Capítulo 5")
        if num == 46:
            p.insert_image(pymupdf.Rect(145, 105, 450, 132), stream=strip_ch5, keep_proportion=False)
            _write_paragraphs(p, 175, 4, seed, seeded_paragraphs)
        elif num == 49:
            p.insert_image(p.rect, stream=decoy_map, keep_proportion=False)
        else:
            _write_paragraphs(p, 110, 5, seed, seeded_paragraphs)

    # --- Págs. 54–57: Epílogo con prosa y URL legítima ---
    for num in range(54, 58):
        p = _add_shell(doc, num, "Epílogo")
        if num == 54:
            p.insert_text((72, 100), "Epílogo: El regreso al valle", fontsize=20, fontname="hebo")
            y = _write_paragraphs(p, 145, 3, seed, seeded_paragraphs)
            url_para = (
                "La edición impresa de esta serie puede consultarse en el catálogo oficial "
                "publicado en https://editorial-norte.org/cronica para todos los lectores interesados."
            )
            seeded_paragraphs.append(url_para)
            for idx, ln in enumerate(_wrap_paragraph(url_para, width=58)):
                p.insert_text((92 if idx == 0 else 72, y), ln, fontsize=11, fontname="cour")
                y += 14
            _write_paragraphs(p, y + 12, 1, seed, seeded_paragraphs)
        else:
            _write_paragraphs(p, 110, 5, seed, seeded_paragraphs)

    # --- Pág. 58: Página final de créditos del grupo (pasa a ilustración) ---
    p58 = _add_shell(doc, 58, "Agradecimientos")
    p58.insert_text((72, 110), "Agradecimientos del grupo", fontsize=20, fontname="hebo")
    p58.insert_text((92, 155), "Gracias por acompañarnos en esta traducción.", fontsize=11, fontname="cour")
    p58.insert_text((92, 180), "Síguenos en https://discord.gg/tallernorte y Patreon.", fontsize=11, fontname="cour")

    # Enlaces GOTO en la continuación del índice (pág. 4) ahora que existen las 58 páginas.
    p4 = doc[3]
    for x, y, _, target in toc_p4:
        p4.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(x - 2, y - 12, 360, y + 4), "page": target})

    assert doc.page_count == 58, doc.page_count
    pdf_path = TMP / "megavolumen-58p.pdf"
    doc.save(pdf_path)
    doc.close()

    t0 = perf_counter()
    book = convert.analyze(pdf_path)
    elapsed = perf_counter() - t0
    print(f"[megavolumen 58p] analyze={elapsed:.2f}s", flush=True)
    assert elapsed < 60.0, f"analyze tardó demasiado: {elapsed:.2f}s"

    # 1) Lista EXACTA de capítulos candidatos (7 secciones, 0 falsos positivos).
    cand_titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    cand_pages = [book.blocks[k].page for k in book.candidates]
    assert cand_pages == [5, 10, 20, 29, 38, 46, 54], list(zip(cand_pages, cand_titles))
    assert [structure.chapter_number(t) for t in cand_titles] == [
        ("prologue", None),
        ("chapter", 1.0),
        ("chapter", 2.0),
        ("chapter", 3.0),
        ("chapter", 4.0),
        ("chapter", 5.0),
        ("epilogue", None),
    ], cand_titles
    assert cand_titles[0] == "Prólogo: El sendero del norte"
    assert cand_titles[1] == "Capítulo 1: El umbral del norte"
    assert "torre del vigía" in cand_titles[2].lower() or "torre del vigia" in cand_titles[2].lower(), cand_titles[2]
    assert "puente de piedra" in cand_titles[3].lower(), cand_titles[3]
    assert "bosque de cristal" in cand_titles[4].lower(), cand_titles[4]
    assert "ciudad sumergida" in cand_titles[5].lower(), cand_titles[5]
    assert cand_titles[6] == "Epílogo: El regreso al valle"
    # Cap. 3 fue recuperado como título oculto en la portadilla sin recuadro (por hueco).
    k3 = book.candidates[3]
    assert book.blocks[k3].opening == convert.HIDDEN_TITLE
    assert book.blocks[k3 + 1].kind == "image" and book.blocks[k3 + 1].page == 29
    assert any(code == "number_sequence" for code, _ in book.blocks[k3].evidence), book.blocks[k3].evidence

    # 2) Lista EXACTA de subtítulos (headings fuera de candidates).
    sub_titles = [
        (book.blocks[k].page, convert._plain(b))
        for k, b in enumerate(book.blocks)
        if b.kind == "heading" and k not in book.candidates
    ]
    assert sub_titles == [
        (2, "Crónica del Alba"),
        (11, "Parte 1"),
        (12, "El lado de Alba"),
        (15, "Parte 2"),
        (16, "El lado de Beretta"),
        (22, "Parte 1"),
        (26, "Parte 2"),
    ], sub_titles

    # 3) Créditos del grupo convertidos en imagen y Epílogo intacto (no marcado como publicidad).
    assert len(book.credit_pages) == 1, book.credit_pages
    assert convert.link_sections(book) == [], [convert._plain(book.blocks[k]) for k in convert.link_sections(book)]

    # 4) 0 texto perdido: cada párrafo de prosa sembrado aparece íntegro en algún bloque.
    all_prose = " ".join(convert._plain(b) for b in book.blocks if b.kind == "p")
    missing_paras = [p for p in seeded_paragraphs if p not in all_prose]
    assert not missing_paras, f"Faltan {len(missing_paras)} párrafos, ej.: {missing_paras[:2]}"

    # 5) EPUB válido y accesible.
    epub_path = TMP / "megavolumen-58p.epub"
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    convert.write_epub(book, chapters, epub_path)
    assert convert.check_epub(epub_path) == [], convert.check_epub(epub_path)
    assert convert.check_accessibility(epub_path) == [], convert.check_accessibility(epub_path)

    # 6) Informe de calidad: 0 avisos inesperados (solo se tolera el aviso Menor 'link' del enlace legítimo
    # sembrado en el Epílogo; si sale cualquier otro aviso sobre texto correcto, falla).
    report = convert.quality_report(book)
    unexpected = [
        i for i in report
        if not (i.kind == "link" and i.level == "Menor" and i.page == 54
                and i.block is not None and "editorial-norte.org" in convert._plain(book.blocks[i.block]))
    ]
    assert unexpected == [], [(i.kind, i.level, i.page, i.title, i.before) for i in unexpected]
