"""Motores de traducción: su API, su URL y su modelo, y los idiomas que se ofrecen."""

# Nombre visible -> tipo de API, URL base y modelo por defecto (los modelos se pueden cambiar en la ventana)
ENGINES = {
    "Google (gratis, sin clave)": {"kind": "google"},
    "Google Cloud (clave)": {"kind": "gcloud", "key": True},
    "DeepL": {"kind": "deepl", "key": True},
    "OpenAI (ChatGPT)": {"kind": "openai", "base": "https://api.openai.com/v1", "model": "gpt-4.1-mini", "key": True},
    # «deepseek-chat» ya no sale en la lista de modelos de DeepSeek (noviembre de 2026): flash y v4-pro
    # calm: lo que hay que mandarle para que no razone antes de contestar. Sin eso razona siempre, y lo cobra como respuesta
    # (api-docs.deepseek.com/guides/thinking_mode, 27-12-2026; medido: 600 tokens sin empezar a traducir cinco frases)
    "DeepSeek": {"kind": "openai", "base": "https://api.deepseek.com", "model": "deepseek-flash", "key": True,
                 "calm": {"thinking": {"type": "disabled"}}},
    "Claude": {"kind": "anthropic", "base": "https://api.anthropic.com/v1", "model": "claude-sonnet-5-6", "key": True},
    # «gemini-2.5-flash» quedó obsoleto y redirige a gemini-3.5-flash-lite (ai.google.dev/gemini-api/docs/models, dic. 2026)
    "Gemini": {"kind": "openai", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
               "model": "gemini-3.5-flash-lite", "key": True},
    "Antigravity (CLI)": {"kind": "cli", "cli": "agy", "model": "Predeterminado", "base": ""},
    "Claude Code (CLI)": {"kind": "cli", "cli": "claude", "model": "Predeterminado", "base": ""},
    "Codex (CLI)": {"kind": "cli", "cli": "codex", "model": "Predeterminado", "base": ""},
    "OpenCode (gratuitos)": {"kind": "opencode", "base": "", "model": ""},
    "OpenCode (mis proveedores)": {"kind": "opencode", "base": "", "model": "", "configured": True},
    "OpenRouter": {"kind": "openai", "base": "https://openrouter.ai/api/v1", "model": "deepseek/deepseek-v4.1-flash",
                   "key": True},
    # Ollama y LM Studio hablan la API de OpenAI en local: la clave sobra, la URL y el modelo los pone el usuario
    "Compatible con OpenAI (Ollama, LM Studio…)": {"kind": "openai", "base": "http://localhost:11434/v1", "model": "",
                                                   "custom": True},
    # Pasarelas que reparten entre modelos gratis de varios proveedores; cada usuario instala y arranca la suya.
    # Sin su clave responden 401: se pide antes de mandar nada
    "FreeLLMAPI (pasarela local)": {"kind": "openai", "base": "http://127.0.0.1:3001/v1", "model": "auto",
                                    "key": True, "gateway": True},
    "OmniRoute (pasarela local)": {"kind": "openai", "base": "http://127.0.0.1:20128/v1", "model": "auto",
                                   "key": True, "gateway": True},
}
GATEWAY_TIP = " Comprueba que la pasarela esté arrancada en tu equipo."
LANGS = {"auto": "Detectar", "es": "Español", "en": "Inglés", "ja": "Japonés", "zh": "Chino", "ko": "Coreano",
         "pt": "Portugués", "fr": "Francés", "it": "Italiano", "de": "Alemán", "ru": "Ruso"}
# Para la instrucción de la IA, que entiende mejor los nombres en inglés
LANG_NAMES = {"auto": "the original language (detect it)", "es": "Spanish", "en": "English", "ja": "Japanese",
              "zh": "Chinese", "ko": "Korean", "pt": "Portuguese", "fr": "French", "it": "Italian", "de": "German",
              "ru": "Russian"}

CONTEXT = 5  # párrafos anteriores que ve la IA: el tono y quién habla no se pierden entre lotes
CHAPTER = 60000  # letras del capítulo original que la IA puede ver entero; uno más largo se resume

AI = ("openai", "anthropic", "opencode", "cli")

VARIANTS = {"": "Sin preferencia", "es-419": "Latinoamérica (neutro)", "es-ES": "España"}


def deepl_host(api_key):
    """Mismo destino para el aviso de privacidad y la petición."""
    return "api-free.deepl.com" if api_key.strip().endswith(":fx") else "api.deepl.com"
