"""Estimación de tokens/coste, lectura de consumo API, cancelación rápida y exportación/importación CSV/TMX."""

import csv
import re
import socket
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

from lnc.motor.convert.text_input import _read_decoded

from .capabilities import PRICES_DATE, known

_CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")

_TLS = threading.local()
_LOCK = threading.Lock()
_ACTIVE = {}  # stop_event -> set de conexiones/respuestas abiertas para cerrarlas al cancelar


def set_cancel_event(stop):
    """Asocia un threading.Event de cancelación al hilo actual de traducción."""
    _TLS.stop = stop


def set_usage_sink(callback):
    """Asocia callback(tokens_entrada, tokens_salida) al hilo actual."""
    _TLS.on_usage = callback


def set_gate(value):
    """Asocia al hilo actual la salida por la que pasa cada petición (budget.Gate): presupuesto, turnos y registro."""
    _TLS.gate = value


def gate():
    return getattr(_TLS, "gate", None)


def _cancel_event():
    return getattr(_TLS, "stop", None)


def is_cancelled():
    stop = _cancel_event()
    return bool(stop is not None and stop.is_set())


def register_response(resp):
    stop = _cancel_event()
    if stop is None or resp is None:
        return
    with _LOCK:
        _ACTIVE.setdefault(stop, set()).add(resp)


def unregister_response(resp):
    stop = _cancel_event()
    if stop is None or resp is None:
        return
    with _LOCK:
        bucket = _ACTIVE.get(stop)
        if bucket:
            bucket.discard(resp)
            if not bucket:
                _ACTIVE.pop(stop, None)


def abort_requests(stop):
    """Cierra los sockets de las peticiones HTTP en vuelo asociadas a stop para pausar al instante."""
    if stop is None:
        return
    with _LOCK:
        items = list(_ACTIVE.pop(stop, ()))
    for resp in items:
        cut(resp)


def cut(resp):
    """Corta la lectura de una respuesta desde otro hilo."""
    try:
        fp = getattr(resp, "fp", None)
        raw = getattr(fp, "raw", None)
        sock = getattr(raw, "_sock", None)
        # El cierre de la respuesta puede esperar el bloqueo de read(); shutdown despierta al lector.
        if sock is None:
            resp.close()
        else:
            sock.shutdown(socket.SHUT_RDWR)
    except (OSError, ValueError):
        pass  # la petición pudo terminar mientras tanto


def report_usage(data):
    """Extrae tokens de entrada/salida de la respuesta JSON de OpenAI/Anthropic/Gemini y notifica al hilo."""
    in_tok, out_tok = extract_usage(data)
    cb = getattr(_TLS, "on_usage", None)
    if cb and (in_tok or out_tok):
        cb(in_tok, out_tok)
    return in_tok, out_tok


def extract_usage(data):
    """Devuelve (tokens_entrada, tokens_salida) desde la respuesta JSON de la API, o (0, 0). OpenAI y su modo
    compatible (Gemini, DeepSeek, OpenRouter) dan usage.prompt_tokens; Claude, input_tokens, con lo que lee de su
    memoria o guarda en ella aparte; la API nativa de Gemini, usageMetadata.promptTokenCount."""
    if not isinstance(data, dict):
        return 0, 0
    usage = data.get("usage")
    meta = data.get("usageMetadata")
    if not isinstance(usage, dict):
        if not isinstance(meta, dict):
            return 0, 0
        usage = {"input_tokens": meta.get("promptTokenCount"), "output_tokens": meta.get("candidatesTokenCount")}

    def many(name):  # lo que no es un número (una pasarela rara) no cuenta: un fallo dejaría el turno ocupado para siempre
        n = usage.get(name)
        return max(0, int(n)) if isinstance(n, int | float) and n < 1e12 else 0

    return (many("prompt_tokens") or many("input_tokens") + many("cache_read_input_tokens") + many("cache_creation_input_tokens"),
            many("completion_tokens") or many("output_tokens"))


def extract_cache(data):
    """(leídos de caché, escritos en caché) de la respuesta JSON de Claude, OpenAI, DeepSeek o Gemini, o (0, 0).
    Estos tokens ya forman parte del total de entrada que devuelve extract_usage(data)."""
    if not isinstance(data, dict):
        return 0, 0
    usage = data.get("usage")
    meta = data.get("usageMetadata")
    if not isinstance(usage, dict):
        if not isinstance(meta, dict):
            return 0, 0
        usage = {"cached_tokens": meta.get("cachedContentTokenCount")}

    def many(source, name):
        n = source.get(name) if isinstance(source, dict) else None
        return max(0, int(n)) if isinstance(n, int | float) and n < 1e12 else 0

    details = usage.get("prompt_tokens_details")
    read = (many(usage, "cache_read_input_tokens") or many(usage, "prompt_cache_hit_tokens")
            or many(details, "cached_tokens") or many(usage, "cached_tokens"))
    return read, many(usage, "cache_creation_input_tokens")


def model_price(model):
    """(usd_entrada_1M, usd_salida_1M) si se conoce el modelo, o None."""
    found = known(model)
    return found.price if found else None


def count_tokens(text):
    """Tokens aproximados de un texto. shortcut: sin el tokenizador de cada modelo; si el uso real se aleja más de un 15 %,
    ajustar aquí las dos proporciones."""
    cjk = len(_CJK.findall(text))
    other = max(0, len(text) - cjk)
    return int(cjk * 1.15 + other / 3.8)


def estimate_cost(texts, model="", overhead_per_batch=450, batch_size=30):
    """Estima tokens de entrada/salida y coste orientativo en USD para texts."""
    if not texts:
        return {"input": 0, "output": 0, "cost_usd": 0.0 if model_price(model) else None, "summary": ""}
    src_tokens = sum(count_tokens(t) for t in texts)
    batches = max(1, (len(texts) + batch_size - 1) // batch_size)
    in_tok = src_tokens + batches * overhead_per_batch
    out_tok = int(src_tokens * 1.25)
    prices = model_price(model)
    cost = None
    if prices:
        cost = (in_tok * prices[0] + out_tok * prices[1]) / 1_000_000.0
    total_str = f"{in_tok + out_tok:,}".replace(",", ".")
    if cost is not None:
        cost_str = f"{cost:.2f}".replace(".", ",") if cost >= 0.01 else "<0,01"
        summary = f"~{total_str} tokens · aprox. ${cost_str} USD (precios de {PRICES_DATE})"
    else:
        summary = f"~{total_str} tokens"
    return {"input": in_tok, "output": out_tok, "cost_usd": cost, "summary": summary}


def format_usage(in_tok, out_tok, model="", usd=None):
    """Texto corto del consumo acumulado en la sesión de traducción."""
    total = in_tok + out_tok
    if not total:
        return ""
    total_str = f"{total:,}".replace(",", ".")
    if usd is None:
        prices = model_price(model)
        if prices:
            usd = (in_tok * prices[0] + out_tok * prices[1]) / 1_000_000.0
    if usd is not None:
        cost_str = f"{usd:.2f}".replace(".", ",") if usd >= 0.01 else "<0,01"
        return f"{total_str} tokens (~${cost_str} USD, precios de {PRICES_DATE})"
    return f"{total_str} tokens"


def export_glossary_csv(pairs, path, delimiter=","):
    """Exporta [(original, traducción)] a un CSV o TSV UTF-8 con BOM (compatible con Excel)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=delimiter)
        writer.writerow(["original", "traduccion"])
        for a, b in pairs:
            if str(a).strip() and str(b).strip():
                writer.writerow([str(a).strip(), str(b).strip()])
    return str(p)


def import_glossary_csv(path):
    """Importa pares [[original, traducción]] desde CSV o TSV (detecta separador y salta cabecera)."""
    raw = _read_decoded(path)  # Excel en español guarda el CSV en Windows-1252: daba un error
    sample = raw[:4096]
    delimiter = "\t" if "\t" in sample else (";" if sample.count(";") > sample.count(",") else ",")
    pairs, seen = [], set()
    for n, row in enumerate(csv.reader(raw.splitlines(), delimiter=delimiter)):
        if len(row) < 2:
            continue
        a, b = row[0].strip(), row[1].strip()
        if not a or not b:
            continue
        if n == 0 and a.lower() in ("original", "source", "termino", "término", "term"):
            continue
        key = a.casefold()
        if key not in seen:
            seen.add(key)
            pairs.append([a, b])
    return pairs


def export_memory_tmx(done, path, src="ja", dst="es"):
    """Exporta traducciones guardadas (con texto original) a un archivo TMX 1.4 estándar."""
    root = ET.Element("tmx", version="1.4")
    ET.SubElement(root, "header", creationtool="LightScriptor", datatype="PlainText",
                  segtype="paragraph", srclang=src or "auto")
    body = ET.SubElement(root, "body")
    written = 0
    for entry in (done or {}).values():
        if not isinstance(entry, dict):
            continue
        source = str(entry.get("source") or "").strip()
        target = str(entry.get("text") or "").strip()
        if not source or not target:
            continue
        tu = ET.SubElement(body, "tu")
        tuv_s = ET.SubElement(tu, "tuv", {"{http://www.w3.org/XML/1998/namespace}lang": entry.get("src") or src or "auto"})
        ET.SubElement(tuv_s, "seg").text = source
        tuv_t = ET.SubElement(tu, "tuv", {"{http://www.w3.org/XML/1998/namespace}lang": entry.get("dst") or dst or "es"})
        ET.SubElement(tuv_t, "seg").text = target
        written += 1
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(p, encoding="utf-8", xml_declaration=True)
    return written


def import_memory_tmx(path, dst="es"):
    """Importa pares [(source, target, src_lang, dst_lang)] desde un archivo TMX 1.4."""
    tree = ET.parse(path)
    root = tree.getroot()
    body = root.find("body")
    if body is None:
        return []
    xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
    out = []
    for tu in body.findall("tu"):
        tuvs = []
        for tuv in tu.findall("tuv"):
            lang = (tuv.attrib.get(xml_lang) or tuv.attrib.get("lang") or "").strip()
            seg = tuv.find("seg")
            text = "".join(seg.itertext()).strip() if seg is not None else ""
            if text:
                tuvs.append((lang, text))
        if len(tuvs) < 2:
            continue
        tgt = next((t for t in tuvs if t[0].lower().startswith((dst or "es").lower())), tuvs[1])
        src_item = next((t for t in tuvs if t is not tgt), tuvs[0])
        out.append((src_item[1], tgt[1], src_item[0] or "auto", tgt[0] or dst or "es"))
    return out
