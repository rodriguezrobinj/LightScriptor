"""Pruebas sintéticas (positivas y negativas) de los detectores de estilo (fase 4) y del lematizador en el motor."""

from lnc.motor import convert
from lnc.motor.quality import lemma

TMP = None

_NOTE = '<span class="nota">Nota breve.</span>'


def _book(paragraphs, **kw):
    """Libro sintético con un título de capítulo y los párrafos dados."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1")] + [B("p", 1, p) for p in paragraphs]
    return convert.Book("Estilo", "", b"", blocks, [0], **kw)


def _apply_all(book, issues):
    """Aplica las ediciones de atrás adelante, como «Arreglar todos»."""
    for issue in sorted((i for i in issues if i.edit), key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)


def test_quality_style_kinds_layers_lazy_thesaurus_and_editor_reexports():
    """Las kinds de estilo pertenecen a capa «style» con confianza medium; sin capa style no salen avisos ni se
    carga el tesauro; y editor.* sigue reexportando el lematizador y los sinónimos."""
    from lnc.editor import editor as ed

    by_kind = {k: (level, layer, conf) for k, _, level, layer, conf in convert.KINDS}
    style_kinds = ("echo", "crutch", "mente", "same-start", "long-sentence", "address", "units", "variant")
    for kind in style_kinds:
        assert by_kind.get(kind) == ("Menor", "style", "medium"), (kind, by_kind.get(kind))

    # Libro con problemas de todos los detectores de estilo
    long_61 = " ".join(["palabra"] * 61) + "."
    book = _book([
        "Él corrió por el pasillo estrecho y siguió corriendo sin parar.",
        "De repente sonó una alarma y de repente se apagaron las luces.",
        "Caminó lentamente, miró fijamente y respiró suavemente.",
        "Entonces abrió la puerta.",
        "Entonces miró hacia fuera.",
        "Entonces salió corriendo.",
        long_61,
        "Vos sabés que sos fuerte y tenés valor.",
        "Tú eres fuerte, tienes valor y quieres ganar.",
        "Subió a Nv. 10 y luego a Nv. 11 y después a Lv. 12.",
        "El bosque oscuro era más obscuro al caer la noche.",
    ])

    # Sin capa style (por defecto), ningún aviso de estilo y el tesauro permanece sin cargar
    saved = lemma._thesaurus
    lemma._thesaurus = None
    try:
        default_report = convert.quality_report(book)
        assert not {i.kind for i in default_report} & set(style_kinds), default_report
        assert lemma._thesaurus is None, "el tesauro no debe cargarse sin capa style"
        style_report = convert.quality_report(book, layers={"style"})
        assert lemma._thesaurus is not None
        assert set(style_kinds) <= {i.kind for i in style_report}, {i.kind for i in style_report}
        assert all(i.layer == "style" and i.confidence == "medium" for i in style_report)
    finally:
        if lemma._thesaurus is None:
            lemma._thesaurus = saved

    # Reexportaciones en el editor
    assert ed.verb_lemma("corría") == lemma.verb_lemma("corría") == "correr"
    assert ed.synonyms("casa") == lemma.synonyms("casa")
    assert ed.synonyms_title("corría") == lemma.synonyms_title("corría") == "Sinónimos de «correr»"
    assert ed._plural("hogar") == lemma._plural("hogar") == "hogares"
    assert ed.match_case("Casa", "hogar") == lemma.match_case("Casa", "hogar") == "Hogar"


def test_quality_style_echo_lemma_and_synonyms():
    """Ecos por raíz verbal en formas distintas («corrió … corriendo») con hasta 5 sinónimos en la solución;
    se excluyen verbos auxiliares y muy comunes."""
    book = _book([
        "Él corrió por el pasillo oscuro y siguió corriendo sin mirar.",
        "Corrió hacia el puente viejo y terminó corriendo hacia el bosque.",
        "Miró la puerta y luego volvió a mirar la puerta cerrada.",
        # Negativos: verbos auxiliares y muy comunes (ser, estar, haber, tener, hacer, ir, poder, decir, ver, dar, querer, saber, parecer, deber)
        "Estuvo haciendo ruido en la sala mientras seguía haciendo gestos.",
        "Tenía miedo del frío y siguió teniendo dudas toda la tarde.",
        "Quiso explicar todo pero seguía queriendo guardar silencio.",
        "Sabía el camino aunque seguía sabiendo que era peligroso.",
        "Debía estudiar más y seguía debiendo favores al gremio.",
        "Diciendo aquello siguió diciendo excusas sin convencer a nadie.",
        "Pudieron cruzar el muro y luego pudieron escapar del patio.",
        "Parecía tranquilo aunque seguía pareciendo agotado por dentro.",
    ])
    found = [i for i in convert.quality_report(book, layers={"style"}) if i.kind == "echo"]
    assert [(i.block, i.confidence, i.edit) for i in found] == [
        (1, "medium", None),
        (2, "medium", None),
        (3, "medium", None),
    ], [(i.block, i.problem, i.solution) for i in found]
    for issue in found:
        assert "Sinónimos:" in issue.solution, issue.solution
        listed = issue.solution.split("Sinónimos:", 1)[1].strip().rstrip(".")
        syns = [s.strip() for s in listed.split(",") if s.strip()]
        assert 1 <= len(syns) <= 5, syns


def test_quality_style_crutch():
    """Muletilla repetida en el mismo párrafo o al principio de dos párrafos seguidos; una sola vez no avisa."""
    book = _book([
        "De repente sonó un trueno y de repente se apagó la vela.",
        "Sin embargo intentó avanzar, sin embargo la puerta seguía cerrada.",
        # Dos párrafos seguidos con la misma muletilla al inicio
        "En ese momento llegó el mensajero.",
        "En ese momento todos guardaron silencio.",
        # Negativos: una sola vez, distintas muletillas o separadas por otro párrafo
        "De repente sonó una flauta lejana.",
        "De pronto se levantó, sin embargo nadie lo notó.",
        "Al parecer la lluvia amainó.",
        "Un rato más tarde salió el sol.",
        "Al parecer ya podían marcharse.",
    ])
    found = [i for i in convert.quality_report(book, layers={"style"}) if i.kind == "crutch"]
    assert [(i.block, i.text, i.confidence, i.edit) for i in found] == [
        (1, "de repente", "medium", None),
        (2, "sin embargo", "medium", None),
        (4, "en ese momento", "medium", None),
    ], found


def test_quality_style_mente():
    """Abuso de adverbios en -mente: ≥3 en la misma oración o ≥4 en el párrafo; 2 en una oración, 3 en oraciones
    distintas y falsos -mente no avisan."""
    book = _book([
        "Caminó lentamente, miró fijamente y suspiró suavemente.",
        "Entró lentamente. Miró fijamente. Habló suavemente. Salió rápidamente.",
        # Negativos: 2 en la misma oración, 3 en oraciones distintas y no adverbios
        "Caminó lentamente y suspiró suavemente.",
        "Entró lentamente. Miró fijamente. Salió rápidamente.",
        "Su mente estaba demente, pero actuó clemente con la simiente.",
        "Espero que comente la noticia y aumente la guardia.",
    ])
    found = [i for i in convert.quality_report(book, layers={"style"}) if i.kind == "mente"]
    assert [(i.block, i.confidence, i.edit) for i in found] == [
        (1, "medium", None),
        (2, "medium", None),
    ], found


def test_quality_style_same_start():
    """3+ párrafos seguidos de narración con el mismo inicio (un aviso en el tercero); se excluyen 2 párrafos,
    palabras cortas o funcionales, diálogos, enumeraciones, párrafos en inglés y títulos."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        # Positivo: 3+ seguidos de narración con la misma palabra
        B("p", 1, "Entonces abrió la puerta."),
        B("p", 1, "Entonces miró hacia el patio."),
        B("p", 1, "Entonces decidió salir."),
        B("p", 1, "Entonces caminó despacio."),  # 4.º de la misma racha: solo un aviso en el tercero
        # Negativo: solo 2 párrafos seguidos
        B("p", 1, "Después recogió su abrigo."),
        B("p", 1, "Después apagó la lámpara."),
        # Negativo: palabras funcionales (artículos, preposiciones, conjunciones, cortas)
        B("p", 1, "El viento soplaba fuerte."),
        B("p", 1, "El cielo estaba gris."),
        B("p", 1, "El camino seguía mojado."),
        B("p", 1, "Pero nadie respondió."),
        B("p", 1, "Pero siguió llamando."),
        B("p", 1, "Pero la casa estaba vacía."),
        B("p", 1, "Por la mañana salieron al campo."),
        B("p", 1, "Por la tarde cruzaron el río."),
        B("p", 1, "Por la noche encendieron fuego."),
        B("p", 1, "Como nadie llegaba, cerraron."),
        B("p", 1, "Como llovía, buscaron techo."),
        B("p", 1, "Como hacía frío, tomaron té."),
        # Negativo: párrafos de diálogo (raya, comillas, ¿¡ tras raya)
        B("p", 1, "—No, no quiero."),
        B("p", 1, "—No lo sé."),
        B("p", 1, "—No importa."),
        B("p", 1, "—Entonces vamos ahora."),
        B("p", 1, "—Entonces abre la puerta."),
        B("p", 1, "—¿Entonces qué hacemos?"),
        B("p", 1, "«Entonces espera aquí.»"),
        B("p", 1, "«Entonces no te muevas.»"),
        B("p", 1, "«Entonces vigila la entrada.»"),
        B("p", 1, "—Eh… ¿qué fue eso?"),
        B("p", 1, "—Eh, mira allí arriba."),
        B("p", 1, "—Eh, ten cuidado."),
        # Negativo: párrafos en inglés (cortos y con palabras de ≥3 letras)
        B("p", 1, "I woke up early in the morning."),
        B("p", 1, "I want to leave this place."),
        B("p", 1, "I am ready for the journey."),
        B("p", 1, "When the wind blew through the valley."),
        B("p", 1, "When the storm reached the mountain."),
        B("p", 1, "When the morning finally arrived."),
        # Negativo: enumeraciones (dos puntos o número a menos de 25 caracteres)
        B("p", 1, "Problema cinco: faltaba agua en el pozo."),
        B("p", 1, "Problema seis: la muralla tenía grietas."),
        B("p", 1, "Problema siete: no quedaban flechas."),
        B("p", 1, "Día Cinco: comenzó a llover sin tregua."),
        B("p", 1, "Día Seis: el río se desbordó."),
        B("p", 1, "Día Siete: despejó al amanecer."),
        B("p", 1, "Habilidad especial: filo ardiente."),
        B("p", 1, "Habilidad mágica: muro de hielo."),
        B("p", 1, "Habilidad pasiva: vista nocturna."),
        B("p", 1, "Paso 1 revisa el mapa."),
        B("p", 1, "Paso 2 prepara el equipo."),
        B("p", 1, "Paso 3 cruza el puente."),
        # Negativo: un título corta la racha
        B("p", 1, "Mientras tanto llovía."),
        B("p", 1, "Mientras tanto esperaban."),
        B("heading", 1, "Capítulo 2"),
        B("p", 1, "Mientras tanto amanecía."),
    ]
    book = convert.Book("Estilo", "", b"", blocks, [0, len(blocks) - 2])
    found = [i for i in convert.quality_report(book, layers={"style"}) if i.kind == "same-start"]
    assert [(i.block, i.text, i.confidence, i.edit) for i in found] == [
        (3, "Entonces", "medium", None),
    ], found


def test_quality_style_long_sentence():
    """Oración de más de 60 palabras sin . ! ? … ni ; avisa con las primeras palabras; 59 palabras o con «;» no."""
    s61 = "Desde aquella mañana luminosa " + " ".join(f"término{n}" for n in range(57)) + "."
    s59 = "Desde aquella mañana luminosa " + " ".join(f"término{n}" for n in range(55)) + "."
    s_semi = (" ".join(f"parte{n}" for n in range(35)) + "; " + " ".join(f"resto{n}" for n in range(35)) + ".")
    book = _book([s61, s59, s_semi])
    found = [i for i in convert.quality_report(book, layers={"style"}) if i.kind == "long-sentence"]
    assert [(i.block, i.confidence, i.edit) for i in found] == [(1, "medium", None)], found
    assert found[0].text.startswith("Desde aquella mañana luminosa"), found[0].text


def test_quality_style_address():
    """Mezcla de voseo y tuteo: solo formas inequívocas si ambos ≥3; «decís»/«venís», ustedes y vosotros no avisan."""
    # 5 tuteo + 3 voseo → avisa las 3 de voseo
    mix_book = _book([
        "Creo que eres valiente y tienes fuerza.",
        "Si quieres venir, puedes acompañarnos.",
        "Tú hablas con mucha calma.",
        "Mirá, vos sabés que sos capaz.",
    ])
    found = [i for i in convert.quality_report(mix_book, layers={"style"}) if i.kind == "address"]
    assert len(found) == 3 and all(i.block == 4 and i.confidence == "medium" and i.edit is None for i in found), found

    # Negativo: menos de 3 de una de las formas
    few_book = _book([
        "Creo que eres valiente, tienes fuerza y puedes ganar.",
        "Mirá, sos capaz.",
    ])
    assert not [i for i in convert.quality_report(few_book, layers={"style"}) if i.kind == "address"]

    # Negativo: «decís» y «venís» son también formas de vosotros
    vosotros_forms = _book([
        "¿Decís qué? No entiendo lo que decís ni por qué decís eso.",
        "¿Venís ahora o venís luego? Dime si venís juntos.",
        "Tú tienes razón, tienes calma y tienes tiempo.",
    ])
    assert not [i for i in convert.quality_report(vosotros_forms, layers={"style"}) if i.kind == "address"]

    # Negativo: ustedes y vosotros (incluido «vos sois» reverencial)
    formal_book = _book([
        "Ustedes tienen razón y ustedes pueden pasar.",
        "Ustedes quieren entrar ahora.",
        "Vosotros sois valientes y vosotros tenéis valor.",
        "Vos sois el guardián y vos tenéis la llave.",
        "Creo que eres fuerte, tienes ánimo y puedes seguir.",
    ])
    assert not [i for i in convert.quality_report(formal_book, layers={"style"}) if i.kind == "address"]


def test_quality_style_units():
    """Mezcla de abreviaturas de nivel entre sí (Nv., Nvl., Lv., Lvl., LV): «nivel N» / «Nivel N» nunca cuentan."""
    book = _book([
        "Alcanzó Nv. 5 tras la batalla.",
        "Su compañero estaba en Nv. 8.",
        "El jefe tenía Nv. 20 y su escolta Nv. 15.",
        f"Consiguió <i>Lv. 9</i> en el gremio.{_NOTE}",
        "El escudo pedía Lvl. 12.",
    ])
    found = [i for i in convert.quality_report(book, layers={"style"}) if i.kind == "units"]
    assert [(i.block, i.confidence) for i in found] == [(4, "medium"), (5, "medium")], found
    assert all(i.edit is not None for i in found)
    _apply_all(book, found)
    assert book.blocks[4].html == f"Consiguió <i>Nv. 9</i> en el gremio.{_NOTE}", book.blocks[4].html
    assert book.blocks[5].html == "El escudo pedía Nv. 12.", book.blocks[5].html

    # Negativo: «Lv 1» ×3 y «nivel 2» / «Nivel 2» ×3 en narración no se mezclan ni se avisan
    narration_book = _book([
        "Estado: Lv 1 en espada, Lv 1 en escudo y Lv 1 en magia.",
        "Tenía una habilidad de nivel 2 y otra de nivel 2, aunque estaba en el nivel 2.",
        "Subió a Nivel 2, luego a Nivel 3 y por fin a Nivel 4.",
    ])
    assert not [i for i in convert.quality_report(narration_book, layers={"style"}) if i.kind == "units"]


def test_quality_style_variant():
    """Variantes léxicas mezcladas (arreglo a la mayoritaria y text = palabra variante); sólo/solo no se avisa."""
    book = _book([
        "El bosque oscuro guardaba una sala oscura y una profunda oscuridad.",
        f"Aquella <i>obscuridad</i> y el cielo obscuro asustaban.{_NOTE}",
        "En septiembre empezó el curso, y otro septiembre volvió.",
        "Llegó en setiembre sin avisar.",
        "Estudió psicología clínica y psicología infantil.",
        "Leyó un manual de sicología antigua.",
        "Durante ese período y el siguiente período descansó.",
        "Fue un periodo breve.",
        "Vio el vídeo dos veces y guardó el vídeo.",
        "El video se cortó.",
        "Tocó el icono verde y luego otro icono.",
        "Pulsó el ícono rojo.",
    ])
    found = [i for i in convert.quality_report(book, layers={"style"}) if i.kind == "variant"]
    assert [(i.block, i.text, i.confidence) for i in found] == [
        (2, "obscuridad", "medium"),
        (4, "setiembre", "medium"),
        (6, "sicología", "medium"),
        (8, "periodo", "medium"),
        (10, "video", "medium"),
        (12, "ícono", "medium"),
    ], [(i.block, i.text, i.before, i.after) for i in found]
    _apply_all(book, found)
    assert book.blocks[2].html == f"Aquella <i>oscuridad</i> y el cielo oscuro asustaban.{_NOTE}", book.blocks[2].html
    assert book.blocks[4].html == "Llegó en septiembre sin avisar."
    assert book.blocks[6].html == "Leyó un manual de psicología antigua."
    assert book.blocks[8].html == "Fue un período breve."
    assert book.blocks[10].html == "El vídeo se cortó."
    assert book.blocks[12].html == "Pulsó el icono rojo."

    # Negativo: el par sólo/solo no se avisa (ambigüedad con el adjetivo «solo»)
    solo_mix = _book([
        "Solo quería descansar.",
        "Solo había tres guardias.",
        "Sólo dijo la verdad.",
        "Sólo miraba el cielo.",
        "El caballero estaba solo.",
    ])
    assert not [i for i in convert.quality_report(solo_mix, layers={"style"}) if i.kind == "variant"]
