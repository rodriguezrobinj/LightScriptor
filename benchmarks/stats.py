"""Proporciones con su intervalo. Los trozos de un mismo caso no son independientes: el intervalo de una métrica remuestrea
casos enteros, no palabras ni párrafos sueltos."""
import math
import random


def wilson(hits, total, z=1.96):
    if not total:
        return None
    p, n = hits / total, total
    middle, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (middle - half) / (1 + z * z / n)), min(1.0, (middle + half) / (1 + z * z / n))


def clustered(pairs, rounds=300):
    """Intervalo del 95 % de sum(aciertos)/sum(total) remuestreando casos. pairs: [(aciertos, total)] uno por caso."""
    pairs = [p for p in pairs if p[1]]
    if len(pairs) < 2:
        return None
    if len(pairs) > 2000:  # con tantos casos basta la aproximación normal de una razón
        hits, total = sum(h for h, _ in pairs), sum(t for _, t in pairs)
        ratio, mean = hits / total, total / len(pairs)
        spread = math.sqrt(sum((h - ratio * t) ** 2 for h, t in pairs) / (len(pairs) - 1)) / (mean * math.sqrt(len(pairs)))
        return max(0.0, ratio - 1.96 * spread), min(1.0, ratio + 1.96 * spread)
    rng, found = random.Random(1), []
    for _ in range(rounds):
        chosen = rng.choices(pairs, k=len(pairs))
        found.append(sum(h for h, _ in chosen) / sum(t for _, t in chosen))
    found.sort()
    return found[int(0.025 * rounds)], found[min(rounds - 1, int(0.975 * rounds))]


def percentile(numbers, share):
    numbers = sorted(numbers)
    return numbers[min(len(numbers) - 1, int(share * len(numbers)))] if numbers else 0.0


def sign_test(better, worse):
    """p de dos colas de la prueba de los signos sobre los casos que cambiaron de resultado."""
    n = better + worse
    if not n:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(better, worse) + 1)) / 2 ** n)
