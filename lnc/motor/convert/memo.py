"""Memoización con cachés accesibles para transferirlas entre procesos."""

import functools


MEMO_SIZE = 50000  # resultados por función de _memo: de sobra para varios libros


def _memo(fn):
    """Como functools.lru_cache de un argumento, con su dict a la vista (.cache): el proceso de trabajo se lo
    pasa a la ventana. Lleno, pierde uno de cada dos: vaciarlo entero (o quitar lo más viejo) dejaba sin nada
    recordado cada informe de un ómnibus que no cabe."""
    cache = {}

    @functools.wraps(fn)
    def memo(arg):
        try:
            return cache[arg]
        except KeyError:
            pass
        if len(cache) >= MEMO_SIZE:
            for old in list(cache)[::2]:
                cache.pop(old, None)
        cache[arg] = value = fn(arg)
        return value

    memo.cache = cache
    return memo


