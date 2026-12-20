"""Pruebas sintéticas (positivas y negativas) de los detectores de lengua y restos de MTL (fase 3)."""

import html

from lnc.motor import convert

TMP = None

_NOTE = '<span class="nota">Nota breve.</span>'


def _book(paragraphs, **kw):
    """Libro sintético con un título de capítulo y los párrafos dados."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1")] + [B("p", 1, p) for p in paragraphs]
    return convert.Book("Lengua", "", b"", blocks, [0], **kw)


def _apply_all(book, issues):
    """Aplica las ediciones de atrás adelante, como «Arreglar todos»."""
    for issue in sorted((i for i in issues if i.edit), key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)


def test_quality_language_kinds_layer_and_confidence():
    """Las 12 kinds nuevas pertenecen a la capa «language» con la confianza esperada y respetan layers."""
    by_kind = {k: (layer, conf) for k, _, _, layer, conf in convert.KINDS}
    expected = {
        "cacophony": ("language", "high"),
        "paronym": ("language", "high"),
        "paronym-check": ("language", "medium"),
        "verb-accent": ("language", "high"),
        "imperative": ("language", "medium"),
        "agreement": ("language", "high"),
        "agreement-verb": ("language", "medium"),
        "english-left": ("language", "medium"),
        "cjk-punct": ("language", "high"),
        "cjk-mark": ("language", "medium"),
        "dialog-action": ("language", "medium"),
        "false-friend": ("language", "medium"),
    }
    for kind, spec in expected.items():
        assert by_kind.get(kind) == spec, (kind, by_kind.get(kind))

    # Con layers={"core"} ninguno de los detectores de lengua se ejecuta
    book = _book(["Padre y hijo.", "Sacó el espada.", "「Hola」"])
    core_only = convert.quality_report(book, layers={"core"})
    assert not {i.kind for i in core_only} & expected.keys(), core_only


def test_quality_language_cacophony():
    """Cacofonía «y»→«e» y «o»→«u» con sus excepciones (diptongos, ¿/¡, siglas, cifras) y conservación de marcas."""
    cases = [
        (f"Ana <i>y Isabel</i> llegaron tarde.{_NOTE}", f"Ana <i>e Isabel</i> llegaron tarde.{_NOTE}"),
        ("Estudió arte y historia antigua.", "Estudió arte e historia antigua."),
        ("Padre y hijo caminaban juntos.", "Padre e hijo caminaban juntos."),
        ("Sonido y imagen fallaban.", "Sonido e imagen fallaban."),
        ("Y Iris sonrió al verlo.", "E Iris sonrió al verlo."),
        ("Tardará siete o ocho días.", "Tardará siete u ocho días."),
        ("Elige uno o otro camino.", "Elige uno u otro camino."),
        ("Sea mujer o hombre, pasará.", "Sea mujer u hombre, pasará."),
        ("O otro día volvemos.", "U otro día volvemos."),
    ]
    fine = [
        "Trajo agua y hielo de la cueva.",
        "Forjó acero y hierro puro.",
        "Estudió el diptongo y hiato.",
        "¿Y Inés dónde se metió?",
        "¡Y hielo por todas partes!",
        "Había 7 o 8 guardias en la puerta.",
        "Estudiaba datos y IA en la torre.",
        "Colaboró con una empresa o ONG local.",
        # Nombres japoneses en «Hi-» de libros reales: la h se aspira
        "Ayano aflojó su agarre y Hiyori estuvo a punto de caer.",
        "Karamori y Hitoribe rechinaron los dientes.",
    ]
    book = _book([c[0] for c in cases] + fine)
    found = [i for i in convert.quality_report(book) if i.kind == "cacophony"]
    assert [(i.block, i.layer, i.confidence) for i in found] == [
        (n, "language", "high") for n in range(1, len(cases) + 1)
    ], [(i.block, i.before) for i in found]
    _apply_all(book, found)
    got = [book.blocks[n].html for n in range(1, len(cases) + 1)]
    assert got == [c[1] for c in cases], [(g, c[1]) for g, c in zip(got, cases) if g != c[1]]


def test_quality_language_paronym_and_check():
    """Parónimos seguros (high con arreglo) y dudosos (paronym-check, medium sin arreglo), con sus excepciones."""
    cases = [
        (f"Te <i>hecho de menos</i> cada día.{_NOTE}", f"Te <i>echo de menos</i> cada día.{_NOTE}"),
        ("Debió a ver sido muy duro.", "Debió haber sido muy duro."),
        ("Podría a ver llegado antes.", "Podría haber llegado antes."),
        ("¡Hay! Me pillaste el dedo.", "¡Ay! Me pillaste el dedo."),
        ("¡Hay, qué susto me diste!", "¡Ay, qué susto me diste!"),
        ("Mira, hay está la salida.", "Mira, ahí está la salida."),
        ("La posada queda por hay.", "La posada queda por ahí."),
        ("Partieron de hay,", "Partieron de ahí,"),
        ("Ay que correr sin parar.", "Hay que correr sin parar."),
        ("¡Valla sorpresa nos espera!", "¡Vaya sorpresa nos espera!"),
        ("Por favor, has lo que puedas.", "Por favor, haz lo que puedas."),
        ("Has caso a tus mayores.", "Haz caso a tus mayores."),
        ("Él tubo que huir solo.", "Él tuvo que huir solo."),
        ("Nadie tubo valor suficiente.", "Nadie tuvo valor suficiente."),
        ("Abría sido mejor esperar.", "Habría sido mejor esperar."),
        ("Ellos abrían llegado tarde.", "Ellos habrían llegado tarde."),
        ("Espero que halla llegado bien.", "Espero que haya llegado bien."),
        ("Aunque halla sido difícil.", "Aunque haya sido difícil."),
        ("Calló al suelo sin fuerzas.", "Cayó al suelo sin fuerzas."),
        ("El caballero calló de rodillas.", "El caballero cayó de rodillas."),
        ("No solo corrió, si no que saltó.", "No solo corrió, sino que saltó."),
        ("Nadie sabía el por qué de aquello.", "Nadie sabía el porqué de aquello."),
        ("Giraban entorno a la hoguera.", "Giraban en torno a la hoguera."),
    ]
    fine = [
        "¡Hay muchos monstruos fuera!",
        "Saltó la valla del jardín.",
        "El tubo metálico se rompió.",
        "Abría la puerta con calma.",
        "El castillo se halla situado en la colina.",
        "Ella se calló al instante.",
        "No sé por qué lo hizo.",
        "Adaptó su entorno a la situación.",
        "El entorno a su alrededor era hostil.",
        "Si no quieres venir, quédate.",
        "Has visto esa torre antes.",
        "Voy a ver el mercado hoy.",
    ]
    book = _book([c[0] for c in cases] + fine)
    found = [i for i in convert.quality_report(book) if i.kind == "paronym"]
    assert [(i.block, i.layer, i.confidence) for i in found] == [
        (n, "language", "high") for n in range(1, len(cases) + 1)
    ], [(i.block, i.before) for i in found]
    _apply_all(book, found)
    got = [book.blocks[n].html for n in range(1, len(cases) + 1)]
    assert got == [c[1] for c in cases], [(g, c[1]) for g, c in zip(got, cases) if g != c[1]]

    # paronym-check: medium, sin arreglo
    check_book = _book([
        "A parte de eso, todo iba bien.",
        "Dejaron lo de más en la mesa.",
        "Llegaron los de más al anochecer.",
        "Las de más esperaron fuera.",
        # Negativos correctos
        "Aparte de eso, nada ocurrió.",
        "Llegaron los de más allá del muro.",
        "Bajaron los de más arriba primero.",
        "Miraron lo de más abajo con calma.",
        "Los de más atrás apenas veían.",
        "Los de más lejos tardaron horas.",
    ])
    checks = [i for i in convert.quality_report(check_book) if i.kind == "paronym-check"]
    assert [(i.block, i.layer, i.confidence, i.edit) for i in checks] == [
        (1, "language", "medium", None),
        (2, "language", "medium", None),
        (3, "language", "medium", None),
        (4, "language", "medium", None),
    ], checks


def test_quality_language_verb_accent():
    """Pretérito sin tilde tras pronombre (high) y tras nombre propio (medium), «está bien/mal», «tú» y «sé»."""
    high_cases = [
        (f"<i>Él miro</i> la puerta cerrada.{_NOTE}", f"<i>Él miró</i> la puerta cerrada.{_NOTE}"),
        ("Ella hablo con calma.", "Ella habló con calma."),
        ("Usted llego justo a tiempo.", "Usted llegó justo a tiempo."),
        ("Todo esta bien.", "Todo está bien."),
        ("¿Esta mal?", "¿Está mal?"),
        ("Tu eres muy valiente.", "Tú eres muy valiente."),
        ("Creo que tu sabes la verdad.", "Creo que tú sabes la verdad."),
        ("No se si vendrá mañana.", "No sé si vendrá mañana."),
        ("No se qué hacer ahora.", "No sé qué hacer ahora."),
        ("Ya lo se!", "Ya lo sé!"),
        ("Lo se, tranquilo.", "Lo sé, tranquilo."),
        ("Yo se qué pasó.", "Yo sé qué pasó."),
    ]
    fine = [
        "A ella miro con respeto.",
        "Con él hablo todas las tardes.",
        "No se lo dije a nadie.",
        "Él solo quería ayudar a su familia.",
        "Ella justo acababa de entrar.",
        "Tu casa queda lejos del puente.",
        "Esta bien hecha la armadura.",
        "Nadie se movió del sitio.",
        "Ella rio sin parar.",
    ]
    book = _book([c[0] for c in high_cases] + fine)
    found = [i for i in convert.quality_report(book) if i.kind == "verb-accent"]
    assert [(i.block, i.layer, i.confidence) for i in found] == [
        (n, "language", "high") for n in range(1, len(high_cases) + 1)
    ], [(i.block, i.before, i.confidence) for i in found]
    _apply_all(book, found)
    got = [book.blocks[n].html for n in range(1, len(high_cases) + 1)]
    assert got == [c[1] for c in high_cases], [(g, c[1]) for g, c in zip(got, high_cases) if g != c[1]]

    # Nombre propio del libro + pretérito sin tilde → medium con arreglo, conservando <i> y nota
    proper_book = _book([
        "Todos conocían a Subaru en la capital.",
        f"Subaru miro la <i>espada</i> rota.{_NOTE}",
        "A Subaru miro con sospecha.",
        "Subaru solo quería descansar.",
        "Subaru rio, terminando su oración.",
    ])
    p_found = [i for i in convert.quality_report(proper_book) if i.kind == "verb-accent"]
    assert [(i.block, i.layer, i.confidence) for i in p_found] == [(2, "language", "medium")], p_found
    assert p_found[0].edit is not None
    _apply_all(proper_book, p_found)
    assert proper_book.blocks[2].html == f"Subaru miró la <i>espada</i> rota.{_NOTE}", proper_book.blocks[2].html


def test_quality_language_imperative():
    """Infinitivo usado como imperativo tras «¡» con adverbio/locución (medium, sin arreglo) y negativos."""
    book = _book([
        "¡Venir aquí ahora mismo!",
        "¡Correr ya antes de que cierren!",
        "¡Callar todos un segundo!",
        "¡Entrar rápido en la casa!",
        "¡Salir de una vez!",
        "¡Venir conmigo!",
        # Negativos correctos
        "¡Correr!",
        "¡A comer!",
        "¡Al ataque!",
        "¡Venid aquí todos!",
        "¡Mujer ya basta!",
    ])
    found = [i for i in convert.quality_report(book) if i.kind == "imperative"]
    assert [(i.block, i.layer, i.confidence, i.edit) for i in found] == [
        (1, "language", "medium", None),
        (2, "language", "medium", None),
        (3, "language", "medium", None),
        (4, "language", "medium", None),
        (5, "language", "medium", None),
        (6, "language", "medium", None),
    ], found
    assert all("¡Venid aquí!" in i.solution and "¡Vengan aquí!" in i.solution for i in found)


def test_quality_language_agreement_and_verb():
    """Concordancia de género (listas cerradas + a tónica con adjetivo) y concordancia de sujeto plural y verbo."""
    cases = [
        (f"Empuñó <i>el espada</i> brillante.{_NOTE}", f"Empuñó <i>la espada</i> brillante.{_NOTE}"),
        ("Extendió un mano temblorosa.", "Extendió una mano temblorosa."),
        ("Entró en este casa antigua.", "Entró en esta casa antigua."),
        ("Abrió ese puerta pesada.", "Abrió esa puerta pesada."),
        ("Aquel noche nevó mucho.", "Aquella noche nevó mucho."),
        ("Limpió el rastro del sangre.", "Limpió el rastro de la sangre."),
        ("Corrió al torre del norte.", "Corrió a la torre del norte."),
        ("Fue la día más largo.", "Fue el día más largo."),
        ("Tenía una problema grave.", "Tenía un problema grave."),
        ("Usaba esta sistema nuevo.", "Usaba este sistema nuevo."),
        ("Siguió esa mapa viejo.", "Siguió ese mapa viejo."),
        ("Vio aquella planeta lejano.", "Vio aquel planeta lejano."),
        (f"Encontró un <i>arma poderoso</i>.{_NOTE}", f"Encontró un <i>arma poderosa</i>.{_NOTE}"),
        ("Bebió el agua frío del pozo.", "Bebió el agua fría del pozo."),
        ("Alzó el hacha afilado.", "Alzó el hacha afilada."),
    ]
    fine = [
        "Llamaron al Espada del reino.",
        "Bebió el agua fría del manantial.",
        "Blandía un arma poderosa.",
        "El agua solo fluía hacia el sur.",
        "Tomó el arma pero no atacó.",
        "El arma cuyo filo brillaba era antigua.",
        "Tuvieron un mano a mano justo.",
        "No creo que la tema de verdad.",
        # Libros reales: «cabeza» y «boca» también son masculinos; tras «agua» no siempre va un adjetivo
        "Es el cabeza de una gran casa noble.",
        "Dee era un cabeza de músculo.",
        "Se hizo famoso por el boca a boca.",
        "Es mejor que sacar el agua cubo por cubo.",
        "Prepárense para el área objetivo.",
    ]
    book = _book([c[0] for c in cases] + fine)
    found = [i for i in convert.quality_report(book) if i.kind == "agreement"]
    assert [(i.block, i.layer, i.confidence) for i in found] == [
        (n, "language", "high") for n in range(1, len(cases) + 1)
    ], [(i.block, i.before) for i in found]
    _apply_all(book, found)
    got = [book.blocks[n].html for n in range(1, len(cases) + 1)]
    assert got == [c[1] for c in cases], [(g, c[1]) for g, c in zip(got, cases) if g != c[1]]

    # agreement-verb: medium con arreglo
    v_cases = [
        (f"<i>Ellos fue</i> al bosque.{_NOTE}", f"<i>Ellos fueron</i> al bosque.{_NOTE}"),
        ("Ellas era muy hábiles.", "Ellas eran muy hábiles."),
        ("Ustedes tiene mucha razón.", "Ustedes tienen mucha razón."),
        ("Ellos dijo la verdad.", "Ellos dijeron la verdad."),
        ("Ellas estaba cansadas.", "Ellas estaban cansadas."),
    ]
    v_fine = [
        "Para ellos fue difícil aceptarlo.",
        "Con ellas era todo más fácil.",
        "Entre ellos había un acuerdo.",
        "Uno de ellos dijo la verdad.",
        "Alguien como ellos puede lograrlo.",
        "Al frente de todos ellos estaba Mitsuha.",
    ]
    v_book = _book([c[0] for c in v_cases] + v_fine)
    v_found = [i for i in convert.quality_report(v_book) if i.kind == "agreement-verb"]
    assert [(i.block, i.layer, i.confidence) for i in v_found] == [
        (n, "language", "medium") for n in range(1, len(v_cases) + 1)
    ], v_found
    _apply_all(v_book, v_found)
    v_got = [v_book.blocks[n].html for n in range(1, len(v_cases) + 1)]
    assert v_got == [c[1] for c in v_cases], [(g, c[1]) for g, c in zip(v_got, v_cases) if g != c[1]]


def test_quality_language_english_left():
    """Fragmentos residuales en inglés fuera de <i>…</i> en párrafos españoles (medium, sin arreglo)."""
    book = _book([
        "Ella murmuró don't worry antes de cruzar el puente hacia la ciudad.",
        "Pensó I’m ready mientras ajustaba su capa oscura de viaje.",
        "El pergamino llevaba of the world grabado en la portada vieja.",
        "Gritó what are you haciendo en la cocina del castillo mientras el resto de los soldados cerraba las puertas del patio trasero.",
        # Negativos: cursiva, párrafo entero en inglés, palabra suelta, glosario
        "Tarareó suavemente <i>The end</i> al cerrar el cuaderno.",
        "Cantaba <i>I'm the king of the world</i> bajo la lluvia.",
        "The castle stood on the hill above the village, and its towers were dark.",
        "Solo pronunció la palabra the y siguió caminando.",
        "Leyó el título of the ring en la placa del gremio.",
        # Libros reales: nombres en inglés con mayúsculas y líneas cortas en inglés
        "Lilina usó la habilidad «Embrace of the Moon» para curarme.",
        "Es un proyecto llamado Master of The Garden, basado en esta obra.",
        "“I don’t get it...”",
        "“That’s a shame.”",
    ])
    found = [i for i in convert.quality_report(book, glossary=["of the ring"]) if i.kind == "english-left"]
    assert [(i.block, i.text, i.layer, i.confidence, i.edit) for i in found] == [
        (1, "don't", "language", "medium", None),
        (2, "I’m", "language", "medium", None),
        (3, "of the", "language", "medium", None),
        (4, "what are you", "language", "medium", None),
    ], found


def test_quality_language_cjk_punct_and_mark():
    """Puntuación CJK en párrafos sin letras CJK (high con arreglo) y marcas 〜/～/・ (medium sin arreglo)."""
    book = _book([
        f"<i>「Hola」</i> dijo ella.{_NOTE}",
        "『Secreto』：uno、dos。¡Bien！¿Qué？（sí）\u3000fin",
        "¡Vamos allá〜!",
        "Dijo adiós～ y partió.",
        "Usó la técnica Espada・Escudo.",
        # Negativos: párrafos con letras CJK (kanji, hiragana, katakana)
        "Leyó 「冒険者」 en el cartel antiguo.",
        "Susurró 「こんにちは」 al entrar.",
        "Activó 「スキル・アップ」 con fuerza.",
    ])
    report = convert.quality_report(book)
    punct = [i for i in report if i.kind == "cjk-punct"]
    marks = [i for i in report if i.kind == "cjk-mark"]
    assert [(i.block, i.layer, i.confidence) for i in punct] == [
        (1, "language", "high"),
        (2, "language", "high"),
    ], punct
    assert [(i.block, i.text, i.layer, i.confidence, i.edit) for i in marks] == [
        (3, "〜", "language", "medium", None),
        (4, "～", "language", "medium", None),
        (5, "・", "language", "medium", None),
    ], marks
    _apply_all(book, punct)
    assert book.blocks[1].html == f"<i>«Hola»</i> dijo ella.{_NOTE}", book.blocks[1].html
    assert book.blocks[2].html == "“Secreto”: uno, dos. ¡Bien! ¿Qué? (sí) fin", book.blocks[2].html


def test_quality_language_dialog_action_and_no_conflict():
    """Incisos con verbo de acción (medium con arreglo) sin chocar con dialog ni dialog-case en ningún sentido."""
    cases = [
        (f"—<i>Hola</i> —sonrió ella.{_NOTE}", f"—<i>Hola</i>. —Sonrió ella.{_NOTE}"),
        ("—¿Sí? —sonrió ella.", "—¿Sí? —Sonrió ella."),
        ("—¡Basta! —asintió él.", "—¡Basta! —Asintió él."),
        ("—Bien —se encogió de hombros.", "—Bien. —Se encogió de hombros."),
        ("—¿En serio? —rio ella.", "—¿En serio? —Rio ella."),
        ("—Vaya —hizo una mueca.", "—Vaya. —Hizo una mueca."),
    ]
    fine = [
        "—Hola —dijo ella.",
        "—¿Sí? —preguntó él.",
        "—¡Ay! —susurró Ana.",
        "—No —suspiró cansado.",
        "—Sonrió al verlo llegar.",
        "—Hola. —Sonrió ella.",
        "—¿Sí? —Rio ella.",
    ]
    book = _book([c[0] for c in cases] + fine)
    found = [i for i in convert.quality_report(book) if i.kind == "dialog-action"]
    assert [(i.block, i.layer, i.confidence) for i in found] == [
        (n, "language", "medium") for n in range(1, len(cases) + 1)
    ], [(i.block, i.before) for i in found]
    _apply_all(book, found)
    got = [html.unescape(book.blocks[n].html) for n in range(1, len(cases) + 1)]
    assert got == [c[1] for c in cases], [(g, c[1]) for g, c in zip(got, cases) if g != c[1]]

    # Tras aplicar dialog-action, ningún párrafo vuelve a avisar dialog-action, dialog-case ni dialog
    after = [i for i in convert.quality_report(book) if i.kind in ("dialog-action", "dialog-case", "dialog")]
    assert not after, [(i.block, i.kind, i.before) for i in after]

    # Y al revés: tras aplicar dialog-case, no salta dialog-action
    dc_book = _book(["—Hola —Dijo ella.", "—¿Vienes? —Preguntó Ana."])
    dc_found = [i for i in convert.quality_report(dc_book) if i.kind == "dialog-case"]
    assert len(dc_found) == 2, dc_found
    _apply_all(dc_book, dc_found)
    dc_after = [i for i in convert.quality_report(dc_book) if i.kind in ("dialog-action", "dialog-case", "dialog")]
    assert not dc_after, dc_after


def test_quality_language_false_friends_and_extended_calques():
    """Falsos amigos («aplicar para», «atender la reunión») y extensión de calque («realizar que», «hacer una decisión»)."""
    ff_book = _book([
        "Aplicó para un puesto en el gremio.",
        "Pensaba aplicar para una beca real.",
        "Aplicaba para el trabajo de escriba.",
        "Tuvo que atender la reunión del consejo.",
        "Atendió a la ceremonia del palacio.",
        "No pudo atender una clase hoy.",
        # Negativos correctos
        "La fuerza que aplicó para abrir la puerta fue enorme.",
        "El médico atendió al herido toda la noche.",
        "Atendió la tienda mientras llovía.",
    ])
    ff = [i for i in convert.quality_report(ff_book) if i.kind == "false-friend"]
    assert [(i.block, i.layer, i.confidence, i.edit) for i in ff] == [
        (1, "language", "medium", None),
        (2, "language", "medium", None),
        (3, "language", "medium", None),
        (4, "language", "medium", None),
        (5, "language", "medium", None),
        (6, "language", "medium", None),
    ], ff

    calque_cases = [
        (f"Al <i>realizar que</i> era tarde, corrió.{_NOTE}",
         f"Al <i>darse cuenta de que</i> era tarde, corrió.{_NOTE}"),
        ("Ella realizó que estaba sola.", "Ella se dio cuenta de que estaba sola."),
        ("Realicé que me había equivocado.", "Me di cuenta de que me había equivocado."),
        ("No realizaba que la seguían.", "No se daba cuenta de que la seguían."),
        ("Ellos realizaron que era una trampa.", "Ellos se dieron cuenta de que era una trampa."),
        ("Debe hacer una decisión pronto.", "Debe tomar una decisión pronto."),
        ("Hizo una decisión difícil.", "Tomó una decisión difícil."),
        ("Hice una decisión firme.", "Tomé una decisión firme."),
        ("Hacía una decisión cada mañana.", "Tomaba una decisión cada mañana."),
        ("Hará una decisión mañana.", "Tomará una decisión mañana."),
        ("Haría una decisión distinta.", "Tomaría una decisión distinta."),
        ("Había hecho una decisión terrible.", "Había tomado una decisión terrible."),
    ]
    calque_fine = [
        "Realizó una gran hazaña en el torneo.",
        "Tenía una tarea sin realizar que debía entregar.",
        "Tomó una decisión difícil ayer.",
    ]
    c_book = _book([c[0] for c in calque_cases] + calque_fine)
    c_found = [i for i in convert.quality_report(c_book) if i.kind == "calque"]
    assert [(i.block, i.layer, i.confidence) for i in c_found] == [
        (n, "language", "high") for n in range(1, len(calque_cases) + 1)
    ], [(i.block, i.before) for i in c_found]
    _apply_all(c_book, c_found)
    c_got = [c_book.blocks[n].html for n in range(1, len(calque_cases) + 1)]
    assert c_got == [c[1] for c in calque_cases], [(g, c[1]) for g, c in zip(c_got, calque_cases) if g != c[1]]


def test_quality_fixes_keep_attributes_emojis_and_valid_spanish():
    """Revisión cruzada: los arreglos automáticos no tocan atributos, emojis ni español correcto, y los
    separadores del libro (<hr>, imagen) no se borran solos."""
    def kinds(paragraph, **kw):
        return {i.kind: i for i in convert.quality_report(_book([paragraph]), **kw) if i.kind != "short"}

    # Un atributo no es texto: ni avisa ni se cambia
    assert "calque" not in kinds('<span class="en base a">La aventura acaba de comenzar.</span>')
    calque = kinds('<span class="realizar que">Ella realizó que la aventura acaba de comenzar.</span>')["calque"]
    assert calque.edit[2] == '<span class="realizar que">Ella se dio cuenta de que la aventura acaba de comenzar.</span>'
    # Un emoji compuesto (ZWJ entre símbolos) no es un invisible; entre letras, sí
    assert "invisible" not in kinds("La familia 👩\u200d👩\u200d👧 llegó tarde a la cena aquella noche.")
    assert "invisible" in kinds("La pala\u200dbra quedó rota tras copiarla del documento original.")
    # «la» pronombre + verbo; «hallar» + participio predicativo: correctos
    assert "agreement" not in kinds("Marta la programa cada lunes para que no se olvide de nada.")
    assert "paronym" not in kinds("El detective halla escondido el dinero en el sótano de la casa.")
    assert kinds("Espero que halla llegado bien a su casa después de tanto tiempo.")["paronym"].edit[2] == (
        "Espero que haya llegado bien a su casa después de tanto tiempo.")
    # Pegadas: solo la palabra detectada, no la que forma otra con lo de antes de una etiqueta
    glued = kinds("El delmundo volvió al anti<i>delmundo</i> otra vez aquella noche.")["glued"]
    assert glued.edit[2] == "El del mundo volvió al anti<i>delmundo</i> otra vez aquella noche."
    # El punto japonés de ancho completo deja un espacio detrás
    assert kinds("La historia empezó。Llegaron tarde。Nadie dijo nada.")["cjk-punct"].edit[2] == (
        "La historia empezó. Llegaron tarde. Nadie dijo nada.")
    # known puede ser un generador
    assert "unknown-word" not in kinds("La atmosfera era densa y nadie quería hablar en voz alta.",
                                       known=(w for w in ["atmosfera"]))

    B = convert.Block

    def breaks(blocks, chapters=None):
        book = convert.Book("Lengua", "", b"", [B("heading", 1, "Capítulo 1")] + blocks, [0])
        return [(i.block, i.confidence, i.edit) for i in convert.quality_report(book, chapters=chapters)
                if i.kind == "scene-break"]

    scene, more = B("p", 1, "Texto de la escena primera que sigue."), B("p", 1, "Más texto de la escena siguiente.")
    ornament = B("break", 1, image=b"png")
    assert breaks([scene, B("p", 1, "* * *"), ornament, more]) == [(3, "medium", None)]
    assert breaks([scene, B("break", 1, "", tag="hr"), more]) == []
    assert breaks([B("break", 1, "", tag="hr"), scene]) == [(1, "medium", None)]
    assert breaks([scene, B("p", 1, "* * *"), B("p", 1, "* * *"), more]) == [(3, "high", (3, 4, ""))]
    # Tras un subtítulo que no es capítulo activo, el separador sí separa escenas
    sub = [scene, B("heading", 1, "Una parte"), B("p", 1, "* * *"), more]
    book = convert.Book("Lengua", "", b"", [B("heading", 1, "Capítulo 1")] + sub, [0, 2])
    assert [i.block for i in convert.quality_report(book) if i.kind == "scene-break"] == [3]
    assert [i.block for i in convert.quality_report(book, chapters=[0]) if i.kind == "scene-break"] == []


def test_quality_dictionary_change_typos_and_ocr_span():
    """Cambiar de diccionario vacía las cachés del informe; erratas de distancia 1 en palabras largas y erratas
    repetidas se avisan; el aviso de OCR sin arreglo subraya su fragmento; una palabra dos veces en el párrafo
    mira todas sus apariciones."""
    from lnc.motor.convert import language

    def found(paragraphs, kind):
        return [i for i in convert.quality_report(_book(paragraphs)) if i.kind == kind]

    # Diccionario propio sin «del» ni «mundo»: «delmundo» ya no son dos palabras pegadas
    glued = ["El delmundo volvió aquella noche sin avisar a nadie."]
    assert found(glued, "glued")
    custom = TMP / f"mini_{id(glued)}"
    custom.with_suffix(".aff").write_text("SET UTF-8\n", encoding="utf-8")
    custom.with_suffix(".dic").write_text("2\nnoche\nnadie\n", encoding="utf-8")
    try:
        assert convert.set_dictionary(str(custom.with_suffix(".dic")))
        assert not found(glued, "glued")
    finally:
        assert convert.set_dictionary("")
    assert language._CUSTOM_DICT == "" and found(glued, "glued")
    assert "_foreign" in convert.report_memos()

    # Errata repetida en el libro con una sola tilde posible: se avisa y se arregla
    repeated = ["La atmosfera era densa.", "La atmosfera pesaba.", "La atmosfera olía a sal."]
    typos = found(repeated, "unknown-word")
    assert [(i.text, bool(i.edit)) for i in typos] == [("atmosfera", True)] * 3, typos
    # Repetida en líneas inglesas cortas, no (Eminence 7)
    assert not found(["«Do you dare mock us?!»", "«We dare not wait!»", "«Do they dare?»",
                      "«We’re being targeted by multiple parties!»"], "unknown-word")
    # A distancia 1 no: palabra válida fuera del diccionario repetida con la buena en el libro (Farming Life 1:
    # «vampira»), ni sin la buena en el libro (Strange Grief 1, Nageki 1: «hormigueante», a una letra de «hormiguearte»)
    assert not found(["La vampira llegó.", "Otra vampira.", "Y la vampira huyó.", "El vampiro, el vampiro y el "
                      "vampiro.", "Sintió un cosquilleo hormigueante en la mano."], "unknown-word")
    # Aviso de OCR sin arreglo (la cursiva parte el fragmento): subraya «delmundo», no el párrafo
    blocks = [convert.Block("p", 1, "El del<i>mundo</i> volvió aquella noche sin avisar a nadie.")]
    issue = next(i for i in convert.quality_report(convert.Book("L", "", b"", blocks, [])) if i.kind == "glued")
    assert issue.edit is None and convert._issue_span(issue, blocks) == (3, 11), issue

    # Misma palabra dos veces: la primera tras «...» no tapa la segunda, y el arreglo no toca la primera
    twice = found(["Era la... atmosfera, sí, la atmosfera del lugar."], "unknown-word")
    assert [(i.text, i.confidence, i.edit) for i in twice] == [("atmosfera", "medium", None)], twice
