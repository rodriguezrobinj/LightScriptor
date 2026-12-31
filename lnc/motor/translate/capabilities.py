"""Lo que cabe en cada modelo y lo que cuesta. Verificado en la documentación oficial el 29-12-2026:
platform.claude.com/docs (about-claude/models/overview y pricing), api-docs.deepseek.com/quick_start/pricing,
ai.google.dev/gemini-api/docs/pricing y developers.openai.com/api/docs/models. Un modelo que no está aquí se trata con
valores prudentes y su coste se da por desconocido: es mejor que un precio viejo.
shortcut: tabla fija en el código; cuando un proveedor cambie precios o modelos, actualizarla aquí con su fecha."""
import dataclasses
import ipaddress
from urllib.parse import urlsplit

from .engines import ENGINES

PRICES_DATE = "dic. 2026"


@dataclasses.dataclass(frozen=True)
class Model:
    """window: tokens de entrada y salida juntos; output: los de la respuesta como mucho; price: USD por millón (entrada,
    salida), el más caro si cambia con la hora; cached: entrada ya guardada por el proveedor; batch: tiene API por lotes."""
    window: int
    output: int
    price: tuple | None = None
    cached: float | None = None
    batch: bool = False


# Trozo del nombre del modelo -> datos; el primero que coincide manda
MODELS = (
    ("claude-opus-5-6", Model(1_000_000, 128_000, (4.00, 20.00), 0.20, True)),
    ("claude-sonnet-5-6", Model(1_000_000, 128_000, (2.00, 10.00), 0.10, True)),
    ("claude-sonnet-5-5", Model(1_000_000, 128_000, (2.00, 10.00), 0.10, True)),
    ("claude-haiku-5-5", Model(1_000_000, 128_000, (0.10, 0.50), 0.01, True)),  # hasta 100.000 tokens de entrada: un lote no llega
    ("claude-sonnet", Model(200_000, 8_192, (3.00, 15.00), 0.30, True)),
    ("claude-haiku", Model(200_000, 8_192, (0.80, 4.00), 0.08, True)),
    ("claude-opus", Model(200_000, 8_192, (15.00, 75.00), 1.50, True)),
    # Precio de hora punta (01-04 y 06-10 UTC entre semana); el resto del día es la mitad
    ("deepseek-v4.1-flash", Model(1_000_000, 384_000, (0.30, 1.20), 0.006)),
    ("deepseek-v4-flash", Model(1_000_000, 384_000, (0.30, 1.20), 0.006)),
    ("deepseek-flash", Model(1_000_000, 384_000, (0.30, 1.20), 0.006)),
    ("deepseek-v4", Model(1_000_000, 384_000, (1.32, 3.96), 0.044)),
    ("gemini-3.5-flash-lite", Model(1_048_576, 65_536, (0.30, 2.50), 0.03, True)),
    ("gemini-3.5-flash", Model(1_048_576, 65_536, (1.50, 9.00), 0.15, True)),
    ("gemini-3.1-flash-lite", Model(1_048_576, 65_536, (0.25, 1.50), 0.025, True)),
    ("gemini-3-flash", Model(1_048_576, 65_536, (0.50, 3.00), 0.05, True)),
    ("gemini-2.5-flash", Model(1_048_576, 65_536, (0.30, 2.50), 0.03, True)),
    ("gpt-4.1-mini", Model(1_047_576, 32_768, (0.40, 1.60), 0.10, True)),
    ("gpt-4.1", Model(1_047_576, 32_768, (2.00, 8.00), 0.50, True)),
    ("gpt-4o-mini", Model(128_000, 16_384, (0.15, 0.60), 0.075, True)),
    ("gpt-4o", Model(128_000, 16_384, (2.50, 10.00), 1.25, True)),
)
UNKNOWN = Model(32_000, 8_192)
LOCAL = Model(8_192, 4_096, (0.0, 0.0))  # Ollama reparte poca memoria si no se le dice otra cosa


def known(model):
    """El Model de ese nombre, o None si no está en la tabla."""
    low = (model or "").strip().lower()
    return next((m for part, m in MODELS if part in low), None) if low else None


GATEWAYS = {urlsplit(engine["base"]).port for engine in ENGINES.values() if engine.get("gateway")}


def at_home(base):
    """¿Esa dirección es un modelo de este equipo o de la red de casa? Una pasarela no: atiende aquí y reparte fuera."""
    where = urlsplit(base)
    host = where.hostname or ""
    try:
        near = ipaddress.ip_address(host).is_private
    except ValueError:
        near = "." not in host or host.endswith(".local")
    return near and where.port not in GATEWAYS


def capabilities(engine, model, window=None, base=""):
    """Los datos con los que se planifica. engine: el de ENGINES; window: la ventana que el usuario puso a mano; base: la
    dirección, si la puso él: una de fuera puede cobrar, y no se sabe cuánto."""
    found = known(model)
    if engine["kind"] == "cli":
        found = UNKNOWN
    elif engine["kind"] == "opencode":
        found = UNKNOWN if engine.get("configured") else dataclasses.replace(UNKNOWN, price=(0.0, 0.0))
    elif engine.get("custom"):
        found = LOCAL if at_home(base) else dataclasses.replace(LOCAL, price=None)
    elif found is None:
        # Las rutas «:free» de OpenRouter no cobran; una pasarela reparte entre quien quiera: no se sabe
        found = dataclasses.replace(UNKNOWN, price=(0.0, 0.0)) if str(model).endswith(":free") else UNKNOWN
    elif engine.get("gateway"):
        found = dataclasses.replace(found, price=None, cached=None, batch=False)
    if window:
        found = dataclasses.replace(found, window=window, output=min(found.output, window // 2))
    return found


def character_price(kind):
    """USD por millón de letras de los motores que cobran así, como (entrada, salida); None si depende de la cuenta."""
    return {"google": (0.0, 0.0), "gcloud": (20.0, 0.0)}.get(kind)
