"""Familias de casos, contexto de un caso y su resultado. Un caso es (familia, semilla, número): con esos tres datos se
vuelve a generar entero, así que su identificador basta para repetirlo."""
import hashlib
import json
import random
import re
import time
import traceback
from dataclasses import dataclass, field

GENERATOR_VERSION = 1  # sube cuando un generador cambia lo que produce con la misma semilla

PASSED, FAILED, SKIPPED, BLOCKED, CANCELLED, UNKNOWN = (
    "aprobado", "fallido", "omitido", "bloqueado", "cancelado", "no evaluable")

# Área del encargo -> casos objetivo
AREAS = {"Extracción PDF": 5000, "Párrafos": 20000, "Capítulos": 10000, "OCR": 10000, "Traducción": 20000,
         "Gramática y tipografía": 10000, "Maquetación PDF": 5000, "EPUB": 5000, "Ilustraciones": 5000,
         "Recuperación y estabilidad": 2000, "Conversiones": 2000}
ENGINES = {"pdf": "Extracción PDF", "paragraphs": "Párrafos", "chapters": "Capítulos", "ocr": "OCR",
           "translation": "Traducción", "grammar": "Gramática y tipografía", "typeset": "Maquetación PDF",
           "epub": "EPUB", "artwork": "Ilustraciones", "recovery": "Recuperación y estabilidad", "conversion": "Conversiones"}
DIFFICULTIES = ("control", "fácil", "media", "difícil", "extrema")
# Casos por familia de cada nivel; «nightly» reparte el objetivo del área entre sus familias
LEVELS = {"quick": 2, "standard": 12, "extreme": 60, "endurance": 5, "nightly": None}

FAMILIES = {}


@dataclass(frozen=True)
class Family:
    engine: str
    name: str
    run: object
    difficulty: str
    lang: str
    variants: int  # combinaciones distintas que sabe hacer; por encima, los casos ya no son únicos
    weight: float  # parte del objetivo del área: las lentas llevan menos
    levels: tuple
    doc: str

    @property
    def key(self):
        return f"{self.engine}.{self.name}"


def family(engine, name, difficulty="media", lang="es", variants=10 ** 6, weight=1.0, levels=()):
    """Registra una familia. La función recibe un Case: genera, llama al motor y apunta lo que comprueba.
    levels: solo en esos niveles (vacío, en todos menos «endurance»)."""
    assert engine in ENGINES and difficulty in DIFFICULTIES, (engine, difficulty)

    def register(fn):
        found = Family(engine, name, fn, difficulty, lang, variants, weight, tuple(levels), (fn.__doc__ or "").strip())
        assert found.key not in FAMILIES, found.key
        FAMILIES[found.key] = found
        return fn
    return register


def case_id(fam, seed, n):
    return f"{fam.key}.{seed}.{n}"


def parse_id(text):
    """(familia, semilla, número) de un identificador."""
    match = re.fullmatch(r"([a-z]+\.[\w-]+)\.(\d+)\.(\d+)", text.strip())
    if not match or match[1] not in FAMILIES:
        raise ValueError(f"No hay ningún caso «{text}».")
    return FAMILIES[match[1]], int(match[2]), int(match[3])


class Stop(Exception):
    """El caso no sigue: omitido, bloqueado o no evaluable, con su motivo."""

    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


@dataclass
class Case:
    """Lo que una familia usa para generar un caso y apuntar su resultado."""
    family: Family
    seed: int
    n: int
    dir: object  # carpeta propia, se borra al acabar
    rng: random.Random = None
    transforms: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)
    values: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)
    digest: str = ""
    healthy: bool = False
    seconds: float = 0.0

    def __post_init__(self):
        self.rng = random.Random(f"{GENERATOR_VERSION}|{self.family.key}|{self.seed}|{self.n}")
        self.healthy = self.family.difficulty == "control"

    def pick(self, name, options):
        """Elige una opción y la deja apuntada como transformación."""
        value = self.rng.choice(options)
        self.apply(name, value)
        return value

    def cycle(self, name, options):
        """Como pick, pero recorre las opciones con el número de caso: pocos casos ya las cubren todas."""
        value = options[self.n % len(options)]
        self.apply(name, value)
        return value

    def apply(self, name, value=True):
        self.transforms.append([name, value if isinstance(value, (int, float, str, bool)) else str(value)])

    def content(self, *parts):
        """Huella de lo generado: dos casos con la misma no cuentan como distintos."""
        h = hashlib.sha256()
        for part in parts:
            if isinstance(part, bytes) and b"%PDF" in part[:64]:  # MuPDF pone en cada copia un identificador al azar
                part = part[:part.rfind(b"/ID")]  # va al final del todo
            h.update(part if isinstance(part, bytes) else str(part).encode("utf-8", "surrogatepass"))
        self.digest = h.hexdigest()[:20]

    def keep(self, name, data):
        """Un archivo que se guarda si el caso falla (para abrirlo y verlo)."""
        self.files[name] = data if isinstance(data, bytes) else str(data).encode("utf-8", "surrogatepass")

    def check(self, name, ok, expected="", got="", critical=False):
        """Una comprobación. critical: el usuario pierde o duplica contenido sin enterarse."""
        self.checks.append({"name": name, "ok": bool(ok), "expected": str(expected)[:600], "got": str(got)[:600],
                            "critical": critical})
        return bool(ok)

    def equal(self, name, expected, got, critical=False):
        return self.check(name, expected == got, repr(expected), repr(got), critical)

    def count(self, metric, hits, total):
        """Suma aciertos y total a una métrica de proporción."""
        old = self.counts.get(metric, (0, 0))
        self.counts[metric] = (old[0] + hits, old[1] + total)

    def value(self, metric, number):
        self.values[metric] = round(float(number), 6)

    def skip(self, reason):
        raise Stop(SKIPPED, reason)

    def blocked(self, reason):
        raise Stop(BLOCKED, reason)

    def unknown(self, reason):
        raise Stop(UNKNOWN, reason)

    def engine(self, fn, *args, **kwargs):
        """Llama al motor y cuenta solo su tiempo, no el del generador."""
        start = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            self.seconds += time.perf_counter() - start


def execute(fam, seed, n, folder):
    """Genera y comprueba un caso: su resultado como diccionario (una línea del registro) y los archivos por guardar."""
    case = Case(fam, seed, n, folder)
    status, reason, start = None, "", time.perf_counter()
    try:
        fam.run(case)
    except Stop as stop:
        status, reason = stop.status, str(stop)
    except Exception as e:  # un motor que se cae es un fallo del caso, no del laboratorio
        status, reason = FAILED, f"{type(e).__name__}: {e}"
        case.keep("error.txt", traceback.format_exc())
        case.checks.append({"name": "sin excepción", "ok": False, "expected": "", "got": reason[:600], "critical": False})
    if status is None:
        status = UNKNOWN if not case.checks else PASSED if all(c["ok"] for c in case.checks) else FAILED
        reason = "" if case.checks else "el caso no comprobó nada"
    signature = hashlib.sha256(json.dumps([fam.key, case.transforms], ensure_ascii=False).encode()).hexdigest()[:16]
    result = {"id": case_id(fam, seed, n), "engine": fam.engine, "family": fam.name, "difficulty": fam.difficulty,
              "lang": fam.lang, "seed": seed, "n": n, "generator": GENERATOR_VERSION, "healthy": case.healthy,
              "transforms": case.transforms, "signature": signature, "digest": case.digest or signature,
              "status": status, "reason": reason, "checks": len(case.checks),
              "failed": [c for c in case.checks if not c["ok"]],
              "counts": case.counts, "values": case.values, "engine_s": round(case.seconds, 4),
              "total_s": round(time.perf_counter() - start, 4)}
    return result, case.files


def load():
    """Registra todas las familias."""
    from benchmarks import evaluation
    evaluation.load()
    return FAMILIES
