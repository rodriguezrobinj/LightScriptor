"""Qué sale del equipo con cada función: qué datos, a dónde van, qué cuesta, dónde se guardan, cómo se borran y la política de quien los
recibe. Es la única lista: la ventana la enseña antes del primer envío a cada destino y en Ayuda → «Qué sale del equipo»."""
import collections
import hashlib
from urllib.parse import urlsplit

from lnc.motor import grammar, translate
from lnc.motor.translate import conditions
from lnc.motor.translate.engines import deepl_host
from lnc.motor.translate.capabilities import GATEWAYS

# Qué pasa con los datos: no salen; van a un programa de este equipo que los reenvía; van fuera, a un servicio o a otro equipo
HERE, RELAY, AWAY = "En este equipo", "Programa de este equipo que lo reenvía", "Fuera de este equipo"
HOME = ("localhost", "127.0.0.1", "::1")
BOOK = "El texto que se traduce o se revisa, los párrafos de alrededor, el glosario y las notas que use el perfil."
SAVED = "LightScriptor guarda lo que llega en su carpeta de datos y junto al libro; se borra quitando esos archivos."
OWN_POLICY = "Quien lo recibe puede conservarlo, según su política."

class Flow(collections.namedtuple("Flow", "name data reach to cost kept link key warning", defaults=("", "", ""))):
    """Un envío. to: la frase que dice a dónde va. key: lo que se recuerda al permitirlo; cambia con el destino y con la función."""
    __slots__ = ()

    @property
    def notice(self):
        """Todo lo que hay que saber antes de enviar, en líneas."""
        lines = [f"Qué se envía: {self.data}", f"A dónde: {self.to}", f"Coste: {self.cost}", f"Qué se guarda: {self.kept}"]
        if self.warning:
            lines.append(self.warning + " Envía solo material autorizado. Consulta Ayuda → Motores de traducción y condiciones de uso.")
        return "\n\n".join(lines + ([f"Su política: {self.link}"] if self.link else []))


def _server(base):
    """Servidor visible y clave de permiso. No mostrar ni guardar credenciales, rutas privadas o parámetros de la URL."""
    try:
        address = urlsplit(base.strip())
        host, port = address.hostname, address.port
    except ValueError:  # al escribir la dirección puede faltar aún un corchete o sobrar un dígito
        host = None
    if not host:
        return "", None, "un servidor sin indicar", "sin servidor"
    server = f"[{host}]" if ":" in host else host
    if port is not None and port != {"https": 443, "http": 80}.get(address.scheme):
        server += f":{port}"
    origin = f"{address.scheme}://{server}"
    route = address.path.rstrip("/") + "?" + address.query
    return host, port, origin, origin + "|" + hashlib.sha256(route.encode()).hexdigest()


def allowed(flow, kept):
    """El mismo criterio para las recetas y la ventana."""
    return flow.reach == HERE or isinstance(kept, list) and flow.key in kept


def translation(name, base="", model="", data=BOOK, use="libro", *, api_key=""):
    """El envío al traducir o pedir algo a la IA con ese motor. use: para qué, porque permitir la sinopsis no es permitir el libro."""
    info = translate.ENGINES[name]
    kind, kept = info["kind"], f"{SAVED} {OWN_POLICY}"

    card = conditions.ENGINES.get(name, conditions.UNKNOWN)
    if data == BOOK and kind in translate.AI:
        limit = f"{translate.CHAPTER:,}".replace(",", ".")
        data += f" Puede incluir el capítulo completo (hasta {limit} caracteres), fichas de personajes y notas de otros tomos."

    def flow(reach, to, cost, kept=kept, link="", place=""):
        policy = link or ("" if info.get("custom") else card.policy)
        return Flow("Traducir y pedir a la IA", data, reach, to, cost, kept, policy, f"v2|{use}|{name}|{place}", card.warning)
    if info.get("cli"):
        history = ("Antigravity puede guardar además la conversación en este equipo." if info["cli"] == "agy" else
                   "A la herramienta se le pide que no guarde la sesión en este equipo.")
        return flow(RELAY, f"{name} usa la sesión de tu equipo. Su proveedor recibe el texto, el glosario y las notas del perfil.",
                    "Consume la cuota o el saldo de tu cuenta. Pon un límite de peticiones.", f"{kept} {history}", card.policy)
    if info.get("configured"):
        provider = model.strip().partition("/")[0] or "sin indicar"
        return flow(RELAY, f"OpenCode usa tus cuentas. El proveedor o la pasarela «{provider}» recibe el libro, el glosario y las notas.",
                    "Puede gastar el saldo de esas cuentas.", f"{kept} OpenCode guarda la sesión en su historial y se borra desde OpenCode.",
                    place=provider)
    if kind == "opencode":
        return flow(RELAY, f"OpenCode envía el texto, el glosario y las notas al proveedor del modelo gratuito «{model or 'sin elegir'}».",
                    "Gratis, con cuota.", f"{SAVED} El proveedor puede guardarlo o usarlo para entrenar: no envíes material confidencial.",
                    card.policy, place=model or "sin elegir")
    if kind.startswith(translate.PLUGIN):
        return flow(RELAY, f"A «{name}», un programa que instalaste en tu equipo. LightScriptor no sabe si lo envía a otro sitio.",
                    "El que diga el complemento.")
    custom = info.get("custom")
    host, port, server, key = _server(base if custom else info.get("base", ""))
    if kind == "deepl":
        host = deepl_host(api_key) if api_key else "api-free.deepl.com o api.deepl.com, según la clave"
    elif kind in ("google", "gcloud"):
        host = "translate.googleapis.com" if kind == "google" else "translation.googleapis.com"
    if info.get("gateway") or custom and host in HOME and port in GATEWAYS:
        return flow(RELAY, f"A la pasarela de tu equipo ({server}), que lo reenvía a sus proveedores. LightScriptor no sabe cuáles son "
                           "ni si lo guardan.", "El de esos proveedores.", place=key)
    if host in HOME:
        if model.lower().endswith("cloud"):  # Ollama: el programa es local, pero el modelo corre en sus servidores
            return flow(RELAY, f"A un programa de tu equipo, que lo reenvía: «{model}» es un modelo en la nube.", "El de tu cuenta en ese servicio.",
                        place=f"nube|{key}|{model}")
        return flow(HERE, "A un programa de tu equipo. No sale de él, salvo que ese programa lo reenvíe.", "Gratis.", SAVED)
    cost = {"google": "Gratis, sin cuenta.", "gcloud": "Gasta los caracteres de tu cuenta de Google Cloud.",
            "deepl": "Gasta los caracteres de tu cuenta de DeepL."}.get(kind) or (
        "El que ponga quien lleva ese servidor." if info.get("custom") else "Se paga por uso con tu clave.")
    return flow(AWAY, f"A {server if custom else host}, por internet.", cost, place=key if custom else host)


def for_order(order, api_key=""):
    """Una revisión automática puede enviar el mismo libro a otro proveedor de OpenCode o de un servidor local."""
    first = translation(order.engine, order.base, order.model, api_key=api_key)
    if not order.ai or not order.reviewer:
        return first
    second = translation(order.engine, order.base, order.reviewer, api_key=api_key)
    if first.key == second.key:
        return first
    return first._replace(reach=second.reach if first.reach == HERE else first.reach,
                          to=f"{first.to} Revisión automática. {second.to}",
                          cost=second.cost if first.reach == HERE else first.cost,
                          kept=second.kept if first.reach == HERE else first.kept,
                          key=f"{first.key}|revisión|{second.key}")


def grammar_check(engine, base=""):
    """El envío al revisar la gramática con ese motor."""
    host, _, server, key = _server(base)
    here = engine == "local" or engine == "custom" and host in HOME
    return Flow("Revisar la gramática", "Los párrafos que se revisan, sin nada más del libro.", HERE if here else AWAY,
                "A LanguageTool, en tu equipo." if here else f"A {host}, por internet." if engine != "custom" else f"A tu servidor, {server}.",
                "Se paga con tu suscripción." if engine == "premium" else "Gratis.",
                "LightScriptor guarda los avisos junto al libro." + ("" if here else f" {OWN_POLICY}"),
                "" if here or engine == "custom" else "https://languagetool.org/legal/privacy", f"gramática|{engine}|{key if engine == 'custom' else host}")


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
    keys = prefs.get("keys") if isinstance(prefs.get("keys"), dict) else {}
    secret = translate.unprotect(keys.get(name, "")) if name == "DeepL" else ""
    flow = translation(name, str(prefs.get("base") or ""), str(models.get(name) or ""), api_key=secret)
    return [flow, grammar_check(*grammar_engine), *OTHERS]
