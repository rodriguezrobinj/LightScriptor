"""Historial diario de palabras netas, sin interfaz."""

from datetime import timedelta


def recent_days(log, today, count):
    """Fechas de más reciente a más antigua, con cero para los días sin escritura."""
    log = log if isinstance(log, dict) else {}
    for offset in range(count):
        key = (today - timedelta(days=offset)).isoformat()
        value = log.get(key, 0)
        yield key, value if type(value) is int else 0


def trim_log(log, today):
    return {key: value for key, value in recent_days(log, today, 365) if value}


def add_words(log, today, words):
    trimmed = trim_log(log, today)
    key = today.isoformat()
    total = trimmed.pop(key, 0) + words
    if total:
        trimmed[key] = total
    return trimmed


def streak(log, today):
    """Cuenta días positivos consecutivos hasta hoy, o hasta ayer si hoy aún no suma."""
    days = iter(recent_days(log, today, 365))
    count = int(next(days)[1] > 0)
    for _, words in days:
        if words <= 0:
            break
        count += 1
    return count
