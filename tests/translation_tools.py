"""Banco de pruebas de la traducción: corpus sintético con semilla, transporte falso programable, reloj virtual y fallos de
disco. Nada de aquí sale a la red ni lee ajustes, claves o libros del usuario."""
import contextlib
import email.message
import io
import itertools
import json
import random
import re
import socket
import threading
import time
from unittest.mock import patch
from urllib.error import HTTPError

from lnc.motor import convert

ICON = '<img class="icono" src="data:image/png;base64,{}" alt=""/>'
WORDS = {
    "en": "the old clock tower stood over a quiet town where nobody remembered who had built it or why the bells rang "
          "only in winter when snow covered every roof and children listened from their windows".split(),
    "es": "la vieja torre del reloj miraba un pueblo tranquilo donde nadie recordaba quién la había levantado ni por qué "
          "las campanas sonaban solo en invierno cuando la nieve cubría los tejados".split(),
    "ja": "古い 時計 の 塔 は 静かな 町 を 見下ろして いた 誰も それを 建てた 人 を 覚えて いない 冬 だけ 鐘 が 鳴る".split(),
    "zh": "古老 的 钟楼 俯瞰着 安静 的 小镇 没有 人 记得 是 谁 建造 了 它 只有 冬天 钟声 才 会 响起".split(),
    "ko": "오래된 시계탑이 조용한 마을을 내려다보고 있었다 아무도 누가 세웠는지 기억하지 못했다 겨울에만 종이 울렸다".split(),
}
NOUNS = "torre reloj pueblo campana nieve tejado invierno ventana puerta calle plaza farol sombra camino".split()
JOIN = {"ja": "", "zh": ""}
STOP = {"ja": "。", "zh": "。"}
DIALOGUE = {"en": ['"Are you ready?"', '"Yes."'], "es": ["—¿Estás listo?", "—Sí."], "ja": ["「準備はいい？」", "「はい」"],
            "zh": ["“准备好了吗？”", "“好的。”"], "ko": ['"준비됐어?"', '"네."']}
NAMES = {"en": "Mira", "es": "Mira", "ja": "ミラ", "zh": "米拉", "ko": "미라"}


def sentence(rng, lang, letters):
    """Una frase de unas letras dadas, siempre la misma con la misma semilla."""
    words, out = WORDS[lang], ""
    glue = JOIN.get(lang, " ")
    while len(out) < letters - 1:
        out += (glue if out else "") + rng.choice(words)
    out = out[:letters - 1].rstrip()
    return out[:1].upper() + out[1:] + STOP.get(lang, ".")


def spanish(text):
    """Traducción de mentira que el informe de calidad da por buena: cambia cada palabra por un nombre y deja etiquetas,
    notas, iconos y números; el diálogo pasa a raya."""
    spot, turn = re.compile(r"<[^>]*>|\[Nota:|⟦\d+⟧|[^\W\d_]+"), itertools.cycle(NOUNS)

    def one(m):
        if m[0][0] in "<[⟦":
            return m[0]
        many = 1 if m[0][0] < "\u3000" else -(-len(m[0]) // 3)  # el japonés y el chino no separan las palabras
        new = " ".join(next(turn) for _ in range(many))
        return new.capitalize() if m[0][0].isupper() else new

    speech = text[:1] in '"“「'
    out = spot.sub(one, text.strip('"“”「」') if speech else text).translate(str.maketrans("。？，", ".?,"))
    return "—" + ("¿" if "?" in out else "") + out if speech else out


def corpus(seed=7, lang="en", chapters=3, paragraphs=8, letters=200, marks=True, dialogue=True):
    """[(título, [párrafos])]: diálogos repetidos, notas, etiquetas anidadas, iconos y un capítulo vacío al final."""
    rng, out = random.Random(f"{seed}-{lang}"), []
    for c in range(chapters):
        lines = []
        for p in range(paragraphs):
            text = sentence(rng, lang, letters)
            if dialogue and p % 4 == 1:
                text = DIALOGUE[lang][p // 4 % 2]
            elif marks and p % 8 == 2:
                text = f"<i>{NAMES[lang]} <b>{text[:20]}</b></i> {text[20:]}"
            elif marks and p % 8 == 3:
                text += " [Nota: " + sentence(rng, lang, 24) + "]"
            elif marks and p % 8 == 6:
                text = text[:30] + ICON.format("QUJD" * 40) + text[30:]
            lines.append(text)
        out.append((f"Chapter {c + 1}: {sentence(rng, 'en', 18)}", lines))
    if marks:
        out.append((f"Chapter {chapters + 1}", []))
    return out


def corpus_book(chapters):
    """Libro en memoria con esos capítulos."""
    blocks, heads = [], []
    for n, (title, lines) in enumerate(chapters):
        heads.append(len(blocks))
        blocks.append(convert.Block("heading", n + 1, title))
        blocks += [convert.Block("p", n + 1, convert._inline(line)) for line in lines]
    return convert.Book("Libro sintético", "Nadie", b"", blocks, heads)


def paragraphs_of(body):
    """{número: párrafo} que lleva una petición de traducir."""
    user = body["messages"][-1]["content"]
    return json.loads(user[user.index("Paragraphs:") + len("Paragraphs:"):])


def http_error(code, retry_after=None, detail=""):
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return HTTPError("https://api.invalid/v1", code, "error", headers, io.BytesIO(detail.encode()))


def reply(data, usage=None, finish="stop"):
    """Respuesta al estilo de OpenAI. data: el objeto JSON, o un texto tal cual."""
    text = data if isinstance(data, str) or data is None else json.dumps(data, ensure_ascii=False)
    out = {"choices": [{"message": {"content": text}, "finish_reason": finish}]}
    if usage:
        out["usage"] = {"prompt_tokens": usage[0], "completion_tokens": usage[1]}
    return out


class FakeTransport:
    """Hace de transport._post. Traduce a «ES:» + texto, salvo que script diga otra cosa: una función (petición número n,
    párrafos, cuerpo) que devuelve una respuesta, lanza un error o da None para lo normal. hold(texto) deja bloqueada la
    petición que lo contenga hasta release()."""

    def __init__(self, script=None, usage=True, say=lambda text: "ES:" + text):
        self.calls, self.script, self.usage, self.say = [], script, usage, say
        self.lock, self.gates, self.active, self.peak = threading.Lock(), {}, 0, 0

    def hold(self, text):
        self.gates[text] = (threading.Event(), threading.Event())
        return self.gates[text]  # (llegó, puede seguir)

    def release(self):
        for _, go in self.gates.values():
            go.set()

    @property
    def texts(self):
        return [t for call in self.calls for t in call["paragraphs"].values()]

    def tokens(self, count):
        """Suma de count(texto) de todos los mensajes enviados."""
        total = 0
        for call in self.calls:
            body = call["body"]
            system = body.get("system", "")
            parts = [p["text"] for p in system] if isinstance(system, list) else [system] if system else []
            total += sum(count(p) for p in parts) + sum(count(m["content"]) for m in body["messages"])
        return total

    def __call__(self, url, headers, body):
        paragraphs = paragraphs_of(body) if "Paragraphs:" in body["messages"][-1]["content"] else {}
        with self.lock:
            n = len(self.calls)
            self.calls.append({"url": url, "headers": headers, "body": body, "paragraphs": paragraphs, "at": time.time()})
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            for text, (arrived, go) in list(self.gates.items()):
                if text in json.dumps(paragraphs, ensure_ascii=False):
                    arrived.set()
                    assert go.wait(20), f"nadie soltó la petición de «{text}»"
            answer = self.script(n, paragraphs, body) if self.script else None
            if answer is None:
                answer = {k: self.say(t["translation"] if isinstance(t, dict) else t) for k, t in paragraphs.items()}
            if isinstance(answer, dict) and "choices" not in answer and "content" not in answer:
                size = len(json.dumps(body, ensure_ascii=False)) // 4, len(json.dumps(answer, ensure_ascii=False)) // 4
                answer = reply(answer, size if self.usage else None)
            return answer
        finally:
            with self.lock:
                self.active -= 1


class FakeBatches:
    """Hace del servicio de envíos aplazados de Claude (transport._post, _get y _lines). outcome(párrafos) da "succeeded" o otra
    clase de resultado; el envío no acaba hasta finish(). Devuelve los resultados al revés, con uno repetido, otro de otro envío
    y una línea rota."""

    def __init__(self, say=lambda text: "ES:" + text, outcome=lambda paragraphs: "succeeded", fail=None):
        self.say, self.outcome, self.fail = say, outcome, fail
        self.sent, self.calls, self.ended, self.cancelled = {}, [], False, False

    def finish(self):
        self.ended = True

    def post(self, url, headers, body):
        self.calls.append((url, headers))
        if url.endswith("/cancel"):
            self.cancelled = True
            return {"processing_status": "canceling"}
        if self.fail:
            raise self.fail
        name = f"msgbatch_{len(self.sent) + 1}"
        self.sent[name] = body["requests"]
        return {"id": name, "processing_status": "in_progress"}

    def get(self, url, headers=None):
        self.calls.append((url, headers))
        many = len(self.sent[url.rsplit("/", 1)[1]])
        return {"processing_status": "ended" if self.ended else "in_progress", "expires_at": "2026-12-28T10:00:00Z",
                "request_counts": {"processing": 0 if self.ended else many, "succeeded": many if self.ended else 0},
                "results_url": "https://otro-servidor.example/results"}

    def lines(self, url, headers):
        self.calls.append((url, headers))
        out = []
        for request in self.sent[url.split("/")[-2]]:
            found = paragraphs_of(request["params"])
            kind = self.outcome(found)
            message = {"content": [{"type": "text", "text": json.dumps({k: self.say(t) for k, t in found.items()},
                                                                         ensure_ascii=False)}],
                       "stop_reason": "end_turn", "usage": {"input_tokens": 100, "output_tokens": 50}}
            out.append(json.dumps({"custom_id": request["custom_id"], "result": {"type": kind} | (
                {"message": message} if kind == "succeeded" else {})}, ensure_ascii=False))
        strange = json.dumps({"custom_id": "de-otro-0", "result": {"type": "succeeded", "message": {"content": "{}"}}})
        return [*reversed(out), out[0], strange, "{rota", ""]

    @contextlib.contextmanager
    def service(self):
        from lnc.motor.translate import transport
        with offline(self.post), patch.object(transport, "_get", self.get), patch.object(transport, "_lines", self.lines):
            yield self


class Clock:
    """Reloj y espera virtuales: esperar adelanta la hora sin parar la prueba."""

    def __init__(self, now=1_800_000_000.0):
        self.now, self.slept, self.lock = now, [], threading.Lock()

    def time(self):
        return self.now

    def sleep(self, seconds):
        with self.lock:
            self.slept.append(seconds)
            self.now += seconds


@contextlib.contextmanager
def offline(transport=None):
    """Sin red: cualquier conexión falla en voz alta. transport ocupa el sitio de transport._post."""
    from lnc.motor import translate

    def refuse(*args, **kwargs):
        raise AssertionError("una prueba quiso salir a la red")

    with patch.object(socket.socket, "connect", refuse), patch.object(translate.transport.urllib.request, "urlopen", refuse):
        if transport is None:
            yield None
        else:
            with patch.object(translate.transport, "_post", transport):
                yield transport


@contextlib.contextmanager
def broken_disk(error=None):
    """Ni el archivo junto al libro ni el almacén local se pueden escribir mientras dure. error: el OSError que dan."""
    from lnc.util import sidefiles
    error = error or OSError(28, "No queda espacio en el disco")

    def fail(*args, **kwargs):
        raise error

    with patch.object(sidefiles, "write_json", fail):
        try:
            from lnc.sesion.translation import store
        except ImportError:  # antes del almacén solo había archivo
            yield
            return
        with patch.object(store, "_fault", fail):
            yield
