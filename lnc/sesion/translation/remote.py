"""Envíos aplazados de un libro (motor/translate/remote): entregarlos, preguntar cómo van, recogerlos y cancelarlos. Antes de salir
queda escrito qué lleva cada lote y lo más que puede costar; al volver, cada resultado va a su párrafo por el nombre del lote. Se
puede cerrar la aplicación entre medias."""
import collections
import dataclasses
import types

from lnc.motor.translate import Budget, Order, Unit, extract_cache, extract_usage, failure, key
from lnc.motor.translate import remote as service
from lnc.motor.translate.budget import cost
from lnc.motor.translate.context import digest
from lnc.motor.translate.extras import count_tokens
from lnc.util.system import disk_reason

from . import store
from .jobs import plan_for, stamp_of


@dataclasses.dataclass
class Sent:
    """Lo entregado. skipped: párrafos que no van (no caben en una petición): se traducen de la forma normal."""
    job: int
    lots: int
    paragraphs: int
    skipped: int
    usd: float | None  # lo más que puede costar


def _worst(order, requests):
    """[(tokens, usd)] de lo más que puede costar cada petición. La cuenta de tokens es aproximada: se aparta el doble."""
    out, price = [], service.price(order)
    for request in requests:
        body = request["params"]
        read = 2 * (count_tokens(body["system"]) + count_tokens(body["messages"][0]["content"])) + 50
        out.append((read + body["max_tokens"], cost(price, read, body["max_tokens"])))
    return out


def prepare(book, order, wanted, limits=None):
    """(lotes, peticiones, costes, párrafos que se quedan) de aplazar esos párrafos. TranslateError si no cabe en los topes o el
    pedido no se puede aplazar. No envía ni apunta nada."""
    if not service.available(order):
        raise failure(f"{order.engine} no tiene envíos aplazados con este modelo: solo los modelos de Claude que constan en la "
                      "tabla de precios.", "modelo")
    if book.direct:  # sin base no quedaría apuntado: al cerrar el libro, lo pagado no se podría recoger
        raise failure("Un envío aplazado se apunta en la base de datos de este equipo, y este libro se guarda solo en su archivo. "
                      "Quita «Guardar como antes» en «Plan y presupuesto…» y vuelve a abrir «Traducir…».", "modo")
    wanted = [k for k in wanted if k not in book.store.away()]
    plan = plan_for(book, order, wanted)
    # Un párrafo que va por trozos necesita varias peticiones y volver a unirlos: se queda para la forma normal
    lots = [lot for lot in plan.lots if lot.requests == 1][:service.MOST_LOTS]
    if not lots:
        raise failure("No hay nada que se pueda aplazar: lo que falta no cabe en una sola petición o ya está enviado.", "contenido")
    summaries = {lot.chapter.id: book.store.summary(lot.chapter.id, stamp_of(order, lot.chapter)) for lot in lots
                 } if order.rules.summary else {}
    for lot in lots if order.rules.summary else ():  # aquí no se pide ninguno: el que falte se hace en este equipo
        if not summaries[lot.chapter.id]:
            summaries[lot.chapter.id] = digest(lot.chapter.texts, order.style.get("names") or ())
    requests = [service.request_of(order, lot, str(n), summaries.get(lot.chapter.id, "")) for n, lot in enumerate(lots)]
    costs, budget = _worst(order, requests), Budget(**{k: v for k, v in (limits or {}).items() if v is not None})
    for tokens, usd in costs:
        budget.keep(budget.reserve(tokens, usd))  # gastado ya: apartado a secas, el siguiente esperaría a que volviera
    inside = {k for lot in lots for u in lot.units for k in (u.id, *u.twins)}
    return lots, requests, costs, len(set(wanted) - inside)


def send(book, order, wanted, api_key, limits=None):
    """Entrega esos párrafos. Devuelve Sent. TranslateError si no se pudo: con lost, no se sabe si el servicio lo recibió, y sus
    párrafos quedan apuntados para no repetirlos sin avisar."""
    lots, requests, costs, skipped = prepare(book, order, wanted, limits)
    with book.lock:
        units = [(lot.chapter.title, [[k, book.version.get(k, 0), n, key(u.text)] for n, u in enumerate(lot.units)
                                      for k in (u.id, *u.twins)]) for lot in lots]
    job = book.store.add_job(order.saved(), limits or {}, units)
    book.store.handing_over(job, costs)
    for n, request in enumerate(requests):
        request["custom_id"] = f"{book.id[:32]}-{job}-{n}"
    try:
        batch = service.send(order, api_key, requests)
    except Exception as error:
        lost = getattr(error, "lost", True)
        refs = book.store.refs(job)
        for n in range(len(lots)):
            book.store.finish(job, n, store.UNKNOWN if lost else store.FAILED, str(error), [_answer(refs[n], costs[n], free=not lost)])
        book.store.end_job(job, "fallido", str(error))
        raise
    try:
        book.store.handed_over(job, batch)
    except OSError as error:  # ya está pagado: sin apuntarlo no se podría recoger, y su id es lo único que queda para buscarlo
        raise failure(f"{order.engine} recibió el envío ({batch}), pero no se pudo apuntar: {disk_reason(error)}. No se puede "
                      "recoger desde aquí; está en la consola del servicio.", "disco") from error
    return Sent(job, len(lots), sum(len(found) for _, found in units), skipped,
                None if costs[0][1] is None else sum(usd for _, usd in costs))


def _answer(ref, held=(0, None), ok=False, free=False, error="", used=(0, 0), usd=0.0, known=False):
    """Cómo acabó un envío, para la cuenta de lo gastado. held: lo que se apartó, que es lo que cuenta si no se sabe."""
    lost = not ok and not free
    return {"ref": ref, "ok": ok, "free": free, "error": error, "input": held[0] if lost else used[0], "output": used[1],
            "usd": held[1] if lost else usd, "known": known}


def waiting(book):
    """Los trabajos que tiene el servicio, del más nuevo al más viejo."""
    return [job for job in book.store.jobs(200) if job["state"] == store.REMOTE and _batch_of(book, job)]


def _batch_of(book, job):
    return next((lot["remote"] for lot in book.store.lots(job["id"]) if lot["remote"]), "")


def cancel(book, job, api_key):
    service.cancel(Order.load(job["request"]), api_key, _batch_of(book, job))


def give_up(book, job):
    """Deja de esperar un envío que el servicio ya no tiene: sus párrafos quedan «en duda», y pedirlos otra vez se pregunta."""
    book.store.end_job(job["id"], "cancelado", "se dejó de esperar: el servicio ya no lo tenía")


def collect(book, job, api_key):
    """Pregunta por el envío y, si acabó, pone cada traducción en su párrafo. Devuelve {"ended", "counts", "expires"} y, si acabó,
    también "put", "late", "failed" y "state". Recogerlo dos veces, resultados repetidos, desordenados o de otro envío no
    cambian nada: cada lote se guarda una vez."""
    order, batch = Order.load(job["request"]), _batch_of(book, job)
    found = service.check(order, api_key, batch)
    if not found["ended"]:
        return found
    arrived, name = {}, f"{book.id[:32]}-{job['id']}-"
    for custom, kind, message in service.results(order, api_key, batch):
        if custom.startswith(name):
            arrived.setdefault(custom.removeprefix(name), (kind, message))
    refs, price, lots = book.store.refs(job["id"]), service.price(order), book.store.lots(job["id"], store.SENT)
    put, late, failed = set(), set(), collections.Counter()
    if not lots:  # ya se recogió: su estado se queda como quedó, salvo que fallara el disco justo al apuntarlo
        if any(j["id"] == job["id"] for j in waiting(book)):
            whole = all(lot["state"] == store.SAVED for lot in book.store.lots(job["id"]))
            book.store.end_job(job["id"], "terminado" if whole else "parcial")
        return found | {"put": put, "late": late, "failed": {}, "state": ""}
    for lot in lots:
        kind, message = arrived.get(str(lot["n"]), ("", None))
        if kind != "succeeded":
            why = service.FAILED.get(kind, "el servicio no devolvió su resultado")
            failed[why] += len(lot["units"])
            book.store.finish(job["id"], lot["n"], store.FAILED if kind in service.FAILED else store.UNKNOWN, why,
                              [_answer(refs[lot["n"]], free=kind in service.FAILED, error=kind)])
            continue
        done, gone = _deliver(book, job, order, lot, message, refs[lot["n"]], price, failed)
        put |= done
        late |= gone
    state = "terminado" if not failed else "parcial"
    book.store.end_job(job["id"], state, ". ".join(why[:1].upper() + why[1:] for why in failed))
    return found | {"put": put, "late": late, "failed": dict(failed), "state": state}


def _deliver(book, job, order, lot, message, ref, price, failed):
    """La respuesta de un lote, a sus párrafos. Uno que cambió desde el envío queda como alternativa (Translation.deliver)."""
    groups = collections.defaultdict(list)
    for k, _, n, print_ in lot["units"]:
        groups[n].append((k, print_))
    units = []
    for n in sorted(groups):
        (first, print_), *twins = groups[n]
        text = book.text.get(first, "")
        units.append(Unit(first, text if key(text) == print_ else "", tuple(k for k, _ in twins)))
    texts, problems = service.read([u.text for u in units], message, order.engine)
    for why in problems.values():
        failed[why] += 1
    raw = message if isinstance(message, dict) else {}
    used = extract_usage(raw)
    read_tok, write_tok = extract_cache(raw)
    cached_price = order.capabilities.cached * service.DISCOUNT if order.capabilities.cached is not None else None
    answer = _answer(ref, ok=True, used=used, usd=cost(price, *used, cached_price, read_tok, write_tok), known=any(used))
    return book.deliver(types.SimpleNamespace(id=job["id"], order=order, expected={k: v for k, v, *_ in lot["units"]}),
                        types.SimpleNamespace(id=lot["n"], units=units),
                        {u.id: text for u, text in zip(units, texts) if text},
                        {units[n].id: why for n, why in problems.items()}, [answer])
