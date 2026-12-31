"""Qué sale del equipo con cada función: qué datos, a dónde van, qué cuesta, dónde se guardan, cómo se borran y la política de quien los
recibe. Es la única lista: la ventana la enseña antes del primer envío a cada destino y en Ayuda → «Qué sale del equipo»."""
import collections
from urllib.parse import urlsplit

from lnc.motor import grammar, translate
from lnc.motor.translate.capabilities import GATEWAYS

# Qué pasa con los datos: no salen; van a un programa de este equipo que los reenvía; van fuera, a un servicio o a otro equipo
HERE, RELAY, AWAY = "En este equipo", "Programa de este equipo que lo reenvía", "Fuera de este equipo"
HOME = ("localhost", "127.0.0.1", "::1")
BOOK = "El texto que se traduce o se revisa, los párrafos de alrededor, el glosario y las notas que use el perfil."
SAVED = "LightScriptor guarda lo que llega en su carpeta de datos y junto al libro; se borra quitando esos archivos."
OWN_POLICY = "Quien lo recibe puede conservarlo, según su política."

POLICIES = {
    "translate.googleapis.com": "https://policies.google.com/privacy",
    "translation.googleapis.com": "https://docs.cloud.google.com/translate/data-usage",
    "api.deepl.com": "https://www.deepl.com/en/pro-data-security",
    "api.openai.com": "https://developers.openai.com/api/docs/guides/your-data",
    "api.deepseek.com": "https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html",
    "api.anthropic.com": "https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data",
    "generativelanguage.googleapis.com": "https://ai.google.dev/gemini-api/terms",
    "openrouter.ai": "https://openrouter.ai/docs/guides/privacy/data-collection",
    "agy": "https://antigravity.google/terms",
    "claude": "https://code.claude.com/docs/en/data-usage",
    "codex": "https://openai.com/policies/row-privacy-policy/",
    "opencode": "https://opencode.ai/legal/privacy-policy",
    "languagetool": "https://languagetool.org/legal/privacy",
}


class Flow(collections.namedtuple("Flow", "name data reach to cost kept link key", defaults=("", ""))):
    """Un envío. to: la frase que dice a dónde va. key: lo que se recuerda al permitirlo; cambia con el destino y con la función."""
    __slots__ = ()

    @property
    def notice(self):
        """Todo lo que hay que saber antes de enviar, en líneas."""
        lines = [f"Qué se envía: {self.data}", f"A dónde: {self.to}", f"Coste: {self.cost}", f"Qué se guarda: {self.kept}"]
        return "\n\n".join(lines + ([f"Su política: {self.link}"] if self.link else []))


def translation(name, base="", model="", data=BOOK, use="libro"):
    """El envío al traducir o pedir algo a la IA con ese motor. use: para qué, porque permitir la sinopsis no es permitir el libro."""
    info = translate.ENGINES[name]
    kind, kept = info["kind"], f"{SAVED} {OWN_POLICY}"

    def flow(reach, to, cost, kept=kept, link="", place=""):
        return Flow("Traducir y pedir a la IA", data, reach, to, cost, kept, link, f"{use}|{name}|{place}")
    if info.get("cli"):
        history = ("Antigravity puede guardar además la conversación en este equipo." if info["cli"] == "agy" else
                   "A la herramienta se le pide que no guarde la sesión en este equipo.")
        return flow(RELAY, f"{name} usa la sesión de tu equipo. Su proveedor recibe el texto, el glosario y las notas del perfil.",
                    "Consume la cuota o el saldo de tu cuenta. Pon un límite de peticiones.", f"{kept} {history}", POLICIES[info["cli"]])
    if info.get("configured"):
        return flow(RELAY, "OpenCode usa tus cuentas: el proveedor o la pasarela del modelo recibe el libro, el glosario y las notas.",
                    "Puede gastar el saldo de esas cuentas.", f"{kept} OpenCode guarda la sesión en su historial y se borra desde OpenCode.")
    if kind == "opencode":
        return flow(RELAY, "OpenCode envía el texto, el glosario y las notas al proveedor del modelo gratuito.", "Gratis, con cuota.",
                    f"{SAVED} El proveedor puede guardarlo o usarlo para entrenar: no envíes material confidencial.", POLICIES["opencode"])
    if kind.startswith(translate.PLUGIN):
        return flow(RELAY, f"A «{name}», un programa que instalaste en tu equipo. LightScriptor no sabe si lo envía a otro sitio.",
                    "El que diga el complemento.")
    address = urlsplit(base if info.get("custom") else info.get("base", ""))
    host = {"google": "translate.googleapis.com", "gcloud": "translation.googleapis.com", "deepl": "api.deepl.com"}.get(
        kind) or address.hostname or "un servidor sin indicar"
    if info.get("gateway") or info.get("custom") and host in HOME and address.port in GATEWAYS:
        return flow(RELAY, "A la pasarela de tu equipo, que lo reenvía a los proveedores que tenga puestos: LightScriptor no sabe cuáles son "
                           "ni si lo guardan.", "El de esos proveedores.")
    if host in HOME:
        if model.lower().endswith("cloud"):  # Ollama: el programa es local, pero el modelo corre en sus servidores
            return flow(RELAY, f"A un programa de tu equipo, que lo reenvía: «{model}» es un modelo en la nube.", "El de tu cuenta en ese servicio.",
                        place="nube")
        return flow(HERE, "A un programa de tu equipo. No sale de él, salvo que ese programa lo reenvíe.", "Gratis.", SAVED)
    cost = {"google": "Gratis, sin cuenta.", "gcloud": "Gasta los caracteres de tu cuenta de Google Cloud.",
            "deepl": "Gasta los caracteres de tu cuenta de DeepL."}.get(kind) or (
        "El que ponga quien lleva ese servidor." if info.get("custom") else "Se paga por uso con tu clave.")
    return flow(AWAY, f"A {host}, por internet.", cost, link=POLICIES.get(host, ""), place=host)


def grammar_check(engine, base=""):
    """El envío al revisar la gramática con ese motor."""
    host = urlsplit(base).hostname or "un servidor sin indicar"
    here = engine == "local" or engine == "custom" and host in HOME
    return Flow("Revisar la gramática", "Los párrafos que se revisan, sin nada más del libro.", HERE if here else AWAY,
                "A LanguageTool, en tu equipo." if here else f"A {host}, por internet." if engine != "custom" else f"A tu servidor, {host}.",
                "Se paga con tu suscripción." if engine == "premium" else "Gratis.",
                "LightScriptor guarda los avisos junto al libro." + ("" if here else f" {OWN_POLICY}"),
                "" if here or engine == "custom" else POLICIES["languagetool"], f"gramática|{engine}|{host}")


OTHERS = (
    Flow("Buscar datos de la serie o del libro", "La serie, el título, el autor y el tomo.", AWAY,
         "A AniList, RanobeDB, Open Library o Google Books, según el botón.", "Gratis.", "Solo lo que aceptes, en el libro.",
         "https://anilist.co/terms"),
    Flow("Buscar una letra en Google Fonts", "El nombre de la letra.", AWAY, "A fonts.googleapis.com.", "Gratis.",
         "La letra, en la carpeta de datos.", "https://developers.google.com/fonts/faq/privacy"),
    Flow("Buscar actualizaciones", "La versión de LightScriptor. Nada del libro ni de tus ajustes.", AWAY,
         "A GitHub, una vez al día. Se apaga en Opciones → Inicio.", "Gratis.", "El instalador, en la carpeta temporal.",
         "https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement"),
    Flow("Descargar extras (EPUBCheck, LanguageTool, Real-ESRGAN e idiomas del OCR)", "Nada del libro. Trabajan después en este equipo.", AWAY,
         "A GitHub y languagetool.org, cuando aceptas la descarga.", "Gratis.", "El programa, en la carpeta de datos.", ""),
    Flow("Sincronización (WebDAV)", "La revisión del libro y, solo si lo marcas, el original.", AWAY, "A tu servidor, con tu cuenta.",
         "El de tu servidor.", "Las diez últimas versiones de cada libro, en tu servidor. La contraseña, cifrada en este equipo. «Quitar» deja "
         "de sincronizar; lo subido se borra en el servidor.", ""),
    Flow("Compartir biblioteca (OPDS) y «Enviar al móvil»", "Los archivos que marques.", AWAY,
         "A los aparatos de tu red local que tengan la dirección. Va sin cifrar.", "Gratis.",
         "Nada en LightScriptor. La biblioteca se comparte hasta que la apagas o sales; «Enviar al móvil», mientras su ventana está abierta.", ""),
    Flow("Enviar a Kindle", "Nada: se abre la página de Amazon y el archivo lo subes tú.", AWAY, "A amazon.com, desde tu navegador.", "Gratis.",
         "Lo que diga Amazon.", "https://www.amazon.com/privacy"),
    Flow("Complementos", "Lo que pida cada uno: funcionan con tus permisos.", RELAY, "LightScriptor no sabe si lo envían a otro sitio.",
         "El que diga el complemento.", "Lo que diga el complemento.", ""),
)


def every(prefs, grammar_engine):
    """Todas las funciones que envían algo, con lo que está elegido ahora. prefs: las de Traducir; grammar_engine: (motor, dirección)."""
    name = prefs.get("engine") if prefs.get("engine") in translate.ENGINES else next(iter(translate.ENGINES))
    models = prefs.get("models") if isinstance(prefs.get("models"), dict) else {}
    return [translation(name, str(prefs.get("base") or ""), str(models.get(name) or "")), grammar_check(*grammar_engine), *OTHERS]
