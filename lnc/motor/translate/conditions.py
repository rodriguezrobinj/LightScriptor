"""Condiciones de los motores integrados. Solo referencias públicas, sin datos de la cuenta."""
from dataclasses import dataclass

REVIEWED = "31/12/2026"
RIGHTS = ("Comprueba que puedes enviar la obra, traducirla y publicar el resultado. La licencia de LightScriptor "
          "no concede esos derechos ni sustituye las condiciones del servicio o del modelo.")
CHECK = "Verifica la edad mínima, la autorización de la cuenta y el uso comercial en tu país y plan."
CREDIT = "Revisa las reglas de atribución y divulgación del modelo y de la editorial. Identifica la intervención de la IA."
ROUTE = ("El destino final puede cambiar. Cada proveedor decide si registra el texto, por cuánto tiempo y si lo usa "
         "para entrenar. No envíes obras confidenciales sin verificar toda la ruta.")
GOOGLE = "https://policies.google.com/terms"
ANTHROPIC = "https://www.anthropic.com/legal/commercial-terms"
OPENAI = "https://openai.com/policies/services-agreement/"
OPENCODE = "https://opencode.ai/legal/terms-of-service"
OC_CODE = ("Licencia del cliente", "https://github.com/anomalyco/opencode")
CLOUD = "https://cloud.google.com/translate"
GC_CREDIT = "Google Translate proporciona las traducciones automáticas de Google Cloud. Muestra su distintivo junto a los resultados."
DL_CREDIT = ("Si ofreces una aplicación a usuarios finales, identifica los resultados sin modificar con la marca DeepL y su "
             "dominio DeepL.com, salvo acuerdo distinto (§8.3.3 del contrato de EE. UU.). Verifica los requisitos de tu edición.")

POLICIES = {
    "translate.googleapis.com": "https://policies.google.com/privacy",
    "translation.googleapis.com": "https://docs.cloud.google.com/translate/data-usage",
    "api.deepl.com": "https://www.deepl.com/en/privacy",
    "api.openai.com": "https://developers.openai.com/api/docs/guides/your-data",
    "api.deepseek.com": "https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html",
    "api.anthropic.com": "https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data",
    "generativelanguage.googleapis.com": "https://ai.google.dev/gemini-api/terms",
    "openrouter.ai": "https://openrouter.ai/docs/guides/privacy/data-collection",
    "agy": "https://antigravity.google/terms",
    "claude": "https://code.claude.com/docs/en/data-usage",
    "codex": "https://openai.com/policies/row-privacy-policy/",
    "opencode": "https://opencode.ai/legal/privacy-policy",
}


@dataclass(frozen=True)
class Terms:
    warning: str
    use: str
    data: str
    cost: str
    terms: str
    policy: str
    credit: str = CREDIT
    links: tuple = ()

    @property
    def sources(self):
        return tuple((title, url) for title, url in (("Condiciones", self.terms), ("Privacidad y datos", self.policy), *self.links) if url)


ENGINES = {
    "Google (gratis, sin clave)": Terms(
        "Vía no oficial. Puede bloquearse. Verifica si Google permite este uso automatizado.",
        "No hay un contrato de Cloud Translation para esta vía. " + CHECK,
        "Google recibe el texto. No se han verificado plazos de conservación ni exclusión del entrenamiento para esta vía.",
        "Sin clave ni cuota garantizada. Puede interrumpirse.", GOOGLE, POLICIES["translate.googleapis.com"],
        "Identifica la traducción automática y su procedencia. Evita sugerir que Google respalda el libro."),
    "Google Cloud (clave)": Terms(
        "Se aplican cuotas. Los resultados automáticos requieren atribución a Google Translate.",
        "API comercial de Google Cloud sujeta al contrato de la cuenta. " + CHECK,
        "Cloud Translation indica que no usa el contenido para entrenar. Procesa el texto durante la petición. Revisa los registros del proyecto.",
        "Por caracteres y según el servicio. Superar una cuota puede interrumpir la traducción.",
        "https://cloud.google.com/terms", POLICIES["translation.googleapis.com"],
        GC_CREDIT + " En páginas indexables, marca el texto automático sin modificar según la guía de HTML.",
        (("Cloud Translation", CLOUD), ("Atribución y distintivos", "https://docs.cloud.google.com/translate/attribution"),
         ("Marcado HTML", "https://docs.cloud.google.com/translate/markup"), ("Cuotas", "https://docs.cloud.google.com/translate/quotas"))),
    "DeepL": Terms(
        "Revisa si tu contrato exige una API de pago para traducción asistida. Comprueba los créditos de DeepL.",
        "El contrato de EE. UU. limita las herramientas de traducción asistida a la API de pago (§3.2.5). Consulta tu versión regional. " + CHECK,
        "Evita datos personales con el plan gratuito. Las garantías de borrado y de exclusión del entrenamiento dependen del producto contratado.",
        "Cuotas y tarifas por caracteres según el plan. Los reintentos pueden consumir cuota.",
        "https://www.deepl.com/en/pro-license", POLICIES["api.deepl.com"], DL_CREDIT,
        (("Contrato de EE. UU.", "https://www.deepl.com/en/pro-license_embedded?region=us"),
         ("Destinos de la API", "https://developers.deepl.com/docs/getting-started/auth"))),
    "OpenAI (ChatGPT)": Terms(
        "Se usa la API de OpenAI. Comprueba la autorización de la organización y los límites de gasto.",
        "La API tiene condiciones comerciales propias. " + CHECK,
        "Sin entrenamiento por defecto. Los registros de abuso se conservan normalmente hasta 30 días, con excepciones por función o contrato.",
        "Facturación y límites de la API por modelo y tokens, independientes de ChatGPT.", OPENAI, POLICIES["api.openai.com"]),
    "DeepSeek": Terms(
        "DeepSeek pide a menores de 18 años leer las condiciones con su representante legal.",
        "Rigen las condiciones de la plataforma para desarrolladores. " + CHECK,
        "La política general puede excluir integraciones externas. Confirma la conservación, el entrenamiento y la ubicación de los datos.",
        "Tarifas por modelo y tokens. Sujeto a saldo y límites del servicio.",
        "https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html", POLICIES["api.deepseek.com"]),
    "Claude": Terms(
        "Verifica la autorización de la cuenta comercial y los límites de edad de Anthropic.",
        "La API se rige por las condiciones comerciales de Anthropic. " + CHECK,
        "Sin entrenamiento por defecto. La API suele eliminar entradas y salidas en 30 días, con excepciones legales, de seguridad o de contrato.",
        "Tarifa por modelo y tokens. Hay límites de uso.", ANTHROPIC, POLICIES["api.anthropic.com"]),
    "Gemini": Terms(
        "La API exige 18 años y restringe los clientes destinados a menores o que probablemente usen menores.",
        "Solo para fines profesionales o empresariales. Revisa además las restricciones regionales.",
        "Los servicios sin pago pueden incluir entrenamiento y revisión humana, con excepciones regionales. No envíes datos sensibles. "
        "El tratamiento y los plazos de seguridad varían según la modalidad.",
        "Cuotas por modelo y proyecto. Puede haber cargos por tokens.", POLICIES["generativelanguage.googleapis.com"],
        "https://policies.google.com/privacy"),
    "Antigravity (CLI)": Terms(
        "La herramienta puede conservar el historial. Revisa los límites de edad y de automatización.",
        "Cliente externo bajo condiciones de Google y de Antigravity. " + CHECK,
        "Pueden guardarse interacciones locales y remotas. Comprueba el plazo y el uso para mejora de modelos en la cuenta.",
        "Consume la cuota del plan seleccionado.", POLICIES["agy"], "https://policies.google.com/privacy", links=(("Google", GOOGLE),)),
    "Claude Code (CLI)": Terms(
        "Las cuentas personales de Claude exigen 18 años. Comprueba si se admite la automatización.",
        "Cliente externo de Anthropic. Distingue entre la cuenta personal y el contrato comercial. " + CHECK,
        "El entrenamiento y la conservación dependen de la cuenta y la configuración. Puede haber registros incluso sin sesión local.",
        "Consume cuota del plan o saldo de la API.", "https://www.anthropic.com/legal/consumer-terms", POLICIES["claude"],
        links=(("Condiciones comerciales", ANTHROPIC),)),
    "Codex (CLI)": Terms(
        "Comprueba la cuenta activa. Las condiciones personales exigen autorización parental para menores de 18 años.",
        "Cliente Apache-2.0. Las cuentas personales exigen al menos 13 años o el mínimo local superior. Para uso comercial revisa el contrato.",
        "En cuentas personales, conservación y entrenamiento según los controles de datos. En la API rigen sus propios plazos.",
        "Cuota del plan o facturación de la API.", "https://openai.com/policies/terms-of-use/", POLICIES["codex"],
        links=(("Licencia del cliente", "https://github.com/openai/codex"), ("API", OPENAI), ("Datos de la API", POLICIES["api.openai.com"]))),
    "OpenCode (gratuitos)": Terms(
        "Los proveedores de modelos gratuitos pueden usar las solicitudes para entrenar.",
        "Cliente MIT. Comprueba la licencia de cada modelo y las condiciones del servicio alojado. " + CHECK,
        ROUTE, "Cuotas gratuitas variables y disponibilidad limitada.", OPENCODE, POLICIES["opencode"], links=(OC_CODE,)),
    "OpenCode (mis proveedores)": Terms(
        "OpenCode puede guardar la sesión. Revisa el proveedor final y su contrato.",
        "Cliente MIT. Comprueba las condiciones del proveedor configurado y de su modelo. " + CHECK,
        ROUTE, "Puede consumir saldo de la cuenta conectada.", OPENCODE, POLICIES["opencode"], links=(OC_CODE,)),
    "OpenRouter": Terms(
        "OpenRouter exige 18 años. El texto puede pasar a otros proveedores.",
        "El uso comercial también depende de la licencia del modelo y las condiciones del proveedor final.",
        ROUTE, "Tarifas, saldo y cuotas según modelo y ruta.", "https://openrouter.ai/terms", POLICIES["openrouter.ai"]),
    "Compatible con OpenAI (Ollama, LM Studio…)": Terms(
        "Una dirección local puede reenviar el texto. Verifica el servidor y la licencia del modelo.",
        "Ollama distribuye su cliente bajo MIT. Sus servicios exigen 18 años. LM Studio tiene condiciones propias de uso personal o "
        "interno de empresa. " + CHECK,
        "En ejecución íntegramente local, los registros dependen del servidor. En la nube verifica entrenamiento y conservación con el operador.",
        "Puede consumir recursos locales, cuotas o saldo del proveedor remoto.", "https://ollama.com/terms", "https://ollama.com/privacy",
        links=(("Cliente Ollama", "https://github.com/ollama/ollama"), ("LM Studio", "https://lmstudio.ai/terms"),
               ("Privacidad de LM Studio", "https://lmstudio.ai/privacy"))),
}

for gateway, repo in (("FreeLLMAPI", "apollodb/FreeLLMAPI"), ("OmniRoute", "diegosouzapw/OmniRoute")):
    ENGINES[f"{gateway} (pasarela local)"] = Terms(
        "La pasarela puede cambiar de proveedor entre peticiones. Comprueba todas las cuentas conectadas.",
        "Proyecto MIT. Comprueba la versión instalada y las condiciones de cada servicio y modelo. " + CHECK,
        ROUTE, "La pasarela puede agotar cuotas o generar cargos en las cuentas conectadas.",
        f"https://github.com/{repo}", "")

UNKNOWN = Terms("Se desconocen las condiciones del complemento.", "Consulta su licencia y la del modelo. " + CHECK,
                ROUTE, "Consulta al responsable del complemento.", "", "")


def publication_notice(engines):
    """Solo menciona motores conocidos. Nunca muestra datos arbitrarios de un archivo importado."""
    if not engines:
        return ""
    names = sorted(engines & ENGINES.keys())
    lines = ["Motores identificados en el texto traducido: " + ", ".join(names) + "."] if names else []
    if engines - ENGINES.keys():
        lines.append("Hay traducciones sin motor identificado. Comprueba su procedencia.")
    lines.extend(dict.fromkeys(ENGINES[name].credit for name in names))
    return "\n\n".join([*lines, RIGHTS, "LightScriptor no añade créditos ni marcado automático al archivo."])
