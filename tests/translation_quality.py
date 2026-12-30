"""Qué errores de traducción encuentra la aplicación sin preguntar a nadie: un corpus sano escrito para esto (nada sale de una
novela), los mismos pares con un error sembrado y los errores que solo ve quien entiende la frase. Para ver la tabla:
    python -m tests.translation_quality"""
import re

from lnc.motor.translate.checks import damage, faults


def told(pairs, people=False):
    """Lo que la aplicación dice de cada par: las marcas rotas, que no se dejan aplicar, o el motivo para pedirlo otra vez.
    people: también las dudas de sentido, que solo se enseñan a la persona."""
    if people:  # aquí dentro: el laboratorio mide también motores anteriores, que no lo tienen
        from lnc.motor.translate import meaning
    return [damage(*pair) or found or (meaning(*pair, "auto") if people else [])
            for pair, found in zip(pairs, faults(pairs, "es", GLOSSARY))]


GLOSSARY = [["Witch Cult", "Culto de la Bruja"], ["silver key", "llave de plata"], ["Guild", "Gremio"], ["mana", "maná"]]
# (original, traducción buena): narración, diálogo, acción, honoríficos, formato y casos en los que lo raro está bien
SOUND = [
    ("The clockmaker opened his shop before dawn, as he had done every day for forty years. Nobody came in until noon.",
     "El relojero abrió la tienda antes del alba, como hacía todos los días desde hacía cuarenta años. No entró nadie hasta el "
     "mediodía."),
    ("Snow had covered the roofs during the night. From the window, Mira counted the chimneys that were still smoking.",
     "La nieve había cubierto los tejados durante la noche. Desde la ventana, Mira contó las chimeneas que aún echaban humo."),
    ("He was not angry. He was tired, and that was far worse.", "No estaba enfadado. Estaba cansado, y eso era mucho peor."),
    ("The clock struck 12.", "El reloj dio las 12."),
    ("The clock struck twelve and the square fell silent.", "El reloj dio las doce y la plaza quedó en silencio."),
    ("There were 1,200 soldiers waiting outside the wall.", "Había 1200 soldados esperando al otro lado de la muralla."),
    ("It took them 3 days to cross the forest. On the last night they heard the wolves.",
     "Tardaron tres días en cruzar el bosque. La última noche oyeron a los lobos."),
    ("“Are you ready?” Mira asked.", "—¿Estás lista? —preguntó Mira."),
    ("“Run!” he shouted. “Don't look back!”", "—¡Corre! —gritó—. ¡No mires atrás!"),
    ("“I kept the silver key in my pocket the whole time,” she admitted. “I was afraid to tell you.”",
     "—Tuve la llave de plata en el bolsillo todo el tiempo —reconoció—. Me daba miedo decírtelo."),
    ("“You again?”", "—¿Tú otra vez?"),
    ("“Yes.”", "—Sí."),
    ("“…”", "—…"),
    ("I kept the <i>silver key</i> in my pocket.", "Guardé la <i>llave de plata</i> en el bolsillo."),
    ("She read the letter <b>twice</b> and burned it.", "Leyó la carta <b>dos veces</b> y la quemó."),
    ("The clock struck 7. [Nota: The western bell.] Everyone went home.",
     "El reloj dio las 7. [Nota: La campana del oeste.] Todos se fueron a casa."),
    ("He pressed ⟦1⟧ on the panel and the door opened.", "Pulsó ⟦1⟧ en el panel y la puerta se abrió."),
    ("The members of the Witch Cult wore black. No one dared to look at them.",
     "Los miembros del Culto de la Bruja vestían de negro. Nadie se atrevía a mirarlos."),
    ("The Guild paid badly, but it paid. That was more than most could say.",
     "El Gremio pagaba mal, pero pagaba. Era más de lo que podía decir la mayoría."),
    ("Her mana was running out. One more spell and she would faint.",
     "Se le acababa el maná. Un hechizo más y se desmayaría."),
    ("“Teto-san, please wait!” The girl ran after her with the umbrella.",
     "—¡Teto-san, espera, por favor! —La chica corrió tras ella con el paraguas."),
    ("“Good morning, senpai.”", "—Buenos días, senpai."),
    ("The blade came down. He rolled aside, felt the wind of it on his neck, and struck back without thinking.",
     "La hoja cayó. Rodó a un lado, sintió el aire en la nuca y devolvió el golpe sin pensar."),
    ("Bang! The door flew off its hinges.", "¡Pum! La puerta saltó de las bisagras."),
    ("Chapter 1: The Clockmaker", "Capítulo 1: El relojero"),
    ("Tokyo, 1998", "Tokio, 1998"),
    ("“What do you mean, he's gone?” The captain put the cup down. “He was here an hour ago.”",
     "—¿Cómo que se ha ido? —El capitán dejó la taza—. Estaba aquí hace una hora."),
    ("It rained. It rained for a week, and the river took the bridge.", "Llovió. Llovió una semana entera, y el río se llevó el "
     "puente."),
    ("“No, no, no,” he muttered. “This can't be happening.”", "—No, no, no —murmuró—. Esto no puede estar pasando."),
    ("She laughed. She laughed until she cried.", "Se rio. Se rio hasta llorar."),
    ("The two sisters shared a room above the bakery. The smell of bread woke them before the bells did.",
     "Las dos hermanas compartían una habitación encima de la panadería. El olor del pan las despertaba antes que las campanas."),
    ("Room 203 was empty. The bed was made, the lamp was cold, and there was no sign of the boy.",
     "La habitación 203 estaba vacía. La cama estaba hecha, la lámpara fría, y del chico no había ni rastro."),
    ("時計台の鐘が鳴ると、町の人々はみな足を止めて空を見上げた。雪が降り始めていた。",
     "Cuando sonó la campana de la torre del reloj, todos en el pueblo se detuvieron y miraron al cielo. Empezaba a nevar."),
    ("「準備はいい？」とミラが聞いた。", "—¿Estás listo? —preguntó Mira."),
    ("第3章 銀の鍵", "Capítulo 3: La llave de plata"),
]
# Lo que solo ve quien entiende la frase: (qué es, original, traducción mala)
SUBTLE = [
    ("género", "“I'm ready,” said Mira, tying her hair.", "—Estoy listo —dijo Mira mientras se recogía el pelo."),
    ("género", "The queen was tired of waiting.", "La reina estaba cansado de esperar."),
    ("género", "“You're the only one I trust, sister.”", "—Eres el único en quien confío, hermana."),
    ("trato", "“Your Majesty, would you follow me?”", "—Majestad, ¿me sigues?"),
    ("trato", "“Shut up and eat, little brother.”", "—Cállese y coma, hermanito."),
    ("trato", "“Captain, permission to speak.” “You have it, sir.”", "—Capitán, permiso para hablar. —Lo tienes, tío."),
    ("sentido", "He did not open the door.", "Abrió la puerta."),
    ("sentido", "She had never seen the sea.", "Había visto el mar muchas veces."),
    ("sentido", "The old man sold his horse to buy medicine.", "El viejo compró un caballo y vendió la medicina."),
]


def sentences(text):
    return re.findall(r"[^.!?…]+[.!?…]+[^\w¿¡—“]*", text)


def _cut(source, text):
    """Sin su última frase, en párrafos de varias."""
    found = sentences(text)
    return "".join(found[:-1]).strip() if len(found) > 1 and len(sentences(source)) > 1 and not re.search(r"<|\[|⟦", text) else None


def _swap(old, new):
    return lambda source, text: text.replace(old, new) if old in text else None


def _number(source, text):
    found = re.search(r"\d+", re.sub(r"⟦\d+⟧", "", text))
    return text.replace(found[0], str(int(found[0]) + 1)) if found and re.search(r"\d", source) else None


def _half(source, text):
    """La primera frase se quedó en inglés."""
    first, rest = sentences(source), sentences(text)
    return first[0] + " " + "".join(rest[1:]) if len(first) > 1 and len(rest) > 1 and source.isascii() else None


SEEDS = {  # qué es -> cómo se estropea una traducción buena; None si ese par no se presta
    "vacía": lambda s, t: "",
    "etiqueta sin cerrar": lambda s, t: re.sub(r"</[ib]>", "", t) if "</" in t else None,
    "nota perdida": lambda s, t: re.sub(r"\[Nota:[^]]*\] ?", "", t) if "[Nota" in t else None,
    "dibujo perdido": _swap("⟦1⟧ ", ""),
    "número cambiado": _number,
    "sin traducir": lambda s, t: s if len(s.split()) > 3 else None,
    "a medio traducir": _half,
    "frase que falta": _cut,
    "frase de más": lambda s, t: t + " Y así fue como todo cambió para siempre en aquel pequeño pueblo olvidado de la montaña."
    if len(s) > 40 else None,
    "frase repetida": lambda s, t: t + " " + sentences(t)[-1].strip() if len(t) > 30 and len(sentences(t)) > 1 else None,
    "término del glosario": lambda s, t: next((t.replace(good, "cosa rara") for term, good in GLOSSARY if term in s), None),
    "diálogo con comillas": lambda s, t: f"“{t[1:]}”" if t[:1] == "—" and len(t) > 2 else None,
    "falta ¿ o ¡": lambda s, t: re.sub("[¿¡]", "", t) if re.search("[¿¡]", t) else None,
}
BLOCKING = ("vacía", "etiqueta sin cerrar", "nota perdida", "dibujo perdido")


def seeded():
    """{error: [(original, traducción estropeada)]}"""
    return {what: [(s, bad) for s, t in SOUND if (bad := spoil(s, t)) is not None and bad != t] for what, spoil in SEEDS.items()}


def measure(people=False):
    """({error: (encontrados, sembrados)}, [(original, traducción sana, falsa alarma)])"""
    found = {what: (sum(map(bool, told(pairs, people))), len(pairs)) for what, pairs in seeded().items()}
    for what in dict.fromkeys(kind for kind, _, _ in SUBTLE):
        pairs = [(s, t) for kind, s, t in SUBTLE if kind == what]
        found[what] = sum(map(bool, told(pairs, people))), len(pairs)
    return found, [(*pair, why) for pair, why in zip(SOUND, told(SOUND, people)) if why]


def blocked():
    """Los pares con las marcas rotas que se dejarían aplicar al libro: tiene que estar vacío."""
    return [(what, pair) for what in BLOCKING for pair in seeded()[what] if not damage(*pair)]


if __name__ == "__main__":
    (rates, _), (seen, alarms) = measure(), measure(people=True)
    print(f"{'':24} {'se repite solo':>14} {'avisa a la persona':>20}")
    for what, (hit, total) in rates.items():
        print(f"{what:24} {hit:7} de {total:3} {seen[what][0]:13} de {total:3}  {seen[what][0] / max(1, total):4.0%}")
    print(f"{'falsas alarmas':24} {'':14} {len(alarms):13} de {len(SOUND):3}  {len(alarms) / len(SOUND):4.0%}")
    for source, text, why in alarms:
        print("   ", text[:70], why)
