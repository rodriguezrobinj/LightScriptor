"""Los traductores que no son una IA: Google gratis, Google Cloud y DeepL. Lo que va entre OPEN y CLOSE no lo tocan. Cada uno
devuelve las traducciones y el idioma de los originales, que con «Detectar» lo dice él."""
import collections
import html
import re
import urllib.parse

from lnc.motor import convert

from . import transport
from .engines import ENGINES
from .segments import LIMITS
from .transport import TranslateError, _request

DEEPL_TARGET = {"en": "EN-US", "pt": "PT-BR", "zh": "ZH-HANS"}  # DeepL ya no acepta "EN" ni "PT" como destino

GOOGLE_TIP = (" Google gratis corta cuando se le pide mucho seguido: espera un rato, o usa Google Cloud, DeepL "
              "o una IA.")

OPEN, CLOSE = "\ufdd0", "\ufdd1"  # nunca son letras: ningún libro las trae
PLUGIN = "plugin-"  # tipo de los motores que ponen los complementos: PLUGIN + su id
SPAN = '<span translate="no">', "</span>"  # así lo pide Google; DeepL, con una etiqueta que se le nombra
KEPT = re.compile(r"<(/?)(?:span|x)\b[^>]*>")


def use_plugins():
    """Pone en ENGINES los complementos de traducir activados hoy y quita los que ya no lo están."""
    from lnc.motor import plugins
    for name in [n for n, info in ENGINES.items() if info["kind"].startswith(PLUGIN)]:
        del ENGINES[name]
    for plugin in plugins.active("translate"):
        kind = PLUGIN + plugin.id
        ENGINES[f"{plugin.name} (complemento)"] = {"kind": kind}
        LIMITS[kind] = LIMITS["deepl"]


def _heard(langs, src):
    """El idioma que más veces detectó el motor, o src si no lo dice."""
    found = collections.Counter(lang for lang in langs if isinstance(lang, str) and lang)
    return found.most_common(1)[0][0] if found else src


def _google(texts, src, dst):
    query = urllib.parse.urlencode({"client": "gtx", "sl": src, "tl": dst, "dt": "t"})

    def ask(text):
        data = _request("Google", lambda: transport._form("https://translate.googleapis.com/translate_a/single?" + query,
                                                {"q": text}), GOOGLE_TIP, sent=(text,))
        try:
            return "".join(part[0] for part in data[0] or () if part and part[0]), data[2] if len(data) > 2 else ""
        except (TypeError, IndexError, KeyError):
            raise TranslateError("Google devolvió una respuesta que no se entiende." + GOOGLE_TIP) from None

    if any(OPEN in t for t in texts):  # la otra puerta de Google gratis entiende HTML, y varios textos por petición
        fields = [("q", _markup(t, *SPAN)) for t in texts]
        data = _request("Google", lambda: transport._form(
            "https://translate.googleapis.com/translate_a/t?" + query + "&format=html", fields), GOOGLE_TIP, sent=texts)
        # sin decirle el idioma, cada respuesta es [texto, idioma]
        parts = [part if isinstance(part, list) else [part] for part in data] if isinstance(data, list) else []
        if len(parts) != len(texts) or not all(part and isinstance(part[0], str) for part in parts):
            raise TranslateError("Google devolvió una respuesta que no se entiende." + GOOGLE_TIP)
        return [_plain(part[0], dst) for part in parts], _heard((part[-1] for part in parts if len(part) > 1), src)
    if len(texts) > 1:  # un párrafo por línea en una sola petición: muchas menos, y Google corta menos
        found, lang = ask("\n".join(" ".join(t.split()) for t in texts))
        lines = found.split("\n")
        if len(lines) == len(texts) and all(line.strip() for line in lines):
            return lines, _heard([lang], src)
    found = [ask(text) for text in texts]  # juntó o perdió líneas: de uno en uno, como antes
    return [text for text, _ in found], _heard((lang for _, lang in found), src)


def _markup(text, opening, closing):
    """Línea como XML/HTML para DeepL y Google: escapada, salvo <i> y <b>, y con lo intocable en su etiqueta."""
    text = convert.INLINE.sub(r"<\1\2>", html.escape(text, quote=False))
    return text.replace(OPEN, opening).replace(CLOSE, closing)


def _plain(text, dst):
    """La respuesta como texto. Google deja un espacio entre una etiqueta y el signo que la sigue o la abre: «</i> ,»."""
    text = html.unescape(KEPT.sub(lambda m: CLOSE if m[1] else OPEN, text))
    french = dst == "fr"  # «Violet !» lleva ahí su espacio
    text = re.sub(rf"({CLOSE}|</[ib]>) +(?=[,.)\]…”{'' if french else ';:!?»'}]|\"(?!\w))", r"\1", text)
    text = re.sub(rf"([(\[“¿¡{'' if french else '«'}]|(?<!\S)\") +(?={OPEN}|<[ib]>)", r"\1", text)
    return text.replace(OPEN, "").replace(CLOSE, "")


def _gcloud(texts, src, dst, api_key):
    if not api_key:
        raise TranslateError("Falta la clave de Google Cloud.")
    body = {"q": [_markup(t, *SPAN) for t in texts], "target": dst, "format": "html"}
    if src != "auto":
        body["source"] = src
    # la clave en una cabecera y no en la URL: las URL acaban en registros de proxies y de errores
    url = "https://translation.googleapis.com/language/translate/v2"
    data = _request("Google Cloud", lambda: transport._post(url, {"X-Goog-Api-Key": api_key.strip()}, body),
                    sent=texts, secret=api_key.strip())
    found = data["data"]["translations"]
    return [_plain(t["translatedText"], dst) for t in found], _heard((t.get("detectedSourceLanguage") for t in found), src)


def _deepl(texts, src, dst, api_key, context):
    if not api_key:
        raise TranslateError("Falta la clave de DeepL.")
    host = "api-free.deepl.com" if api_key.strip().endswith(":fx") else "api.deepl.com"  # las gratuitas acaban en :fx
    body = {"text": [_markup(t, "<x>", "</x>") for t in texts],
            "target_lang": DEEPL_TARGET.get(dst, dst.upper()), "tag_handling": "xml"}
    if any(OPEN in t for t in texts):
        body["ignore_tags"] = ["x"]
    if src != "auto":
        body["source_lang"] = src.upper()
    if context:
        body["context"] = "\n".join(original for original, _ in context)  # DeepL no cobra el contexto
    data = _request("DeepL", lambda: transport._post(f"https://{host}/v2/translate",
                                           {"Authorization": f"DeepL-Auth-Key {api_key.strip()}"}, body),
                    sent=texts, secret=api_key.strip())
    found = data["translations"]
    return [_plain(t["text"], dst) for t in found], _heard((t.get("detected_source_language") for t in found), src)


def ask(kind, texts, src, dst, api_key="", context=()):
    """Una petición al motor de ese tipo: ([una traducción por texto, en orden], idioma de los originales)."""
    if kind == "google":
        return _google(texts, src, dst)
    if kind.startswith(PLUGIN):
        from lnc.motor import plugins
        try:
            found, heard = plugins.translate(kind.removeprefix(PLUGIN), [_markup(t, "<x>", "</x>") for t in texts], src, dst)
        except plugins.PluginError as e:
            raise transport.failure(str(e), "modelo") from e
        return [_plain(t, dst) for t in found], _heard([heard], src)
    if kind == "gcloud":
        return _gcloud(texts, src, dst, api_key)
    return _deepl(texts, src, dst, api_key, context)
