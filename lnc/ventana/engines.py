"""Los motores de traducción que se pueden usar ya, con lo guardado en Opciones, y lo que costaría cada uno: para las ventanas que piden
algo suelto (editor bilingüe, historia, rótulos) sin pasar por «Traducir»."""
import collections

from lnc.motor import translate


class Engine(collections.namedtuple("Engine", "name key model base ai")):
    __slots__ = ()

    @property
    def label(self):
        return f"{self.name} · {self.model}" if self.model else self.name

    def __repr__(self):  # la clave no sale en el registro
        return f"Engine({self.label})"


def _prefs(app):
    prefs = app.settings.get("translate")
    return prefs if isinstance(prefs, dict) else {}


def chosen(app):
    """El motor elegido en «Traducir»."""
    return str(_prefs(app).get("engine") or "")


def ready(app):
    """[Engine] de los que tienen lo que les hace falta: su clave y su modelo."""
    prefs, out = _prefs(app), []
    models, keys = (prefs.get(k) if isinstance(prefs.get(k), dict) else {} for k in ("models", "keys"))
    for name, info in translate.ENGINES.items():
        key = translate.unprotect(str(keys.get(name) or "")).strip()
        model = str(models.get(name) or info.get("model") or "").strip()
        base = (str(prefs.get("base") or "") if info.get("custom") else "") or info.get("base", "")
        if not (info.get("key") and not key or "model" in info and not model):
            out.append(Engine(name, key, model, base, info["kind"] in translate.AI))
    return out


def cost(engine, texts):
    """Lo que costaría traducir texts, en una frase."""
    info = translate.ENGINES[engine.name]
    if engine.ai:
        said = translate.estimate_cost(texts, engine.model)["summary"]
        return said if "USD" in said or info.get("custom") else said + " · precio desconocido"
    price = translate.character_price(info["kind"])
    if price is None:
        return "según tu cuenta"
    usd = sum(map(len, texts)) * price[0] / 1e6
    return f"aprox. {usd:.3f} USD".replace(".", ",") if usd else "gratis"
